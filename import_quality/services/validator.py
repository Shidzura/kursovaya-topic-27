"""Сервис импорта и контроля качества CSV-данных.

Правила проверки и идемпотентность (SHA-256 от нормализованных значений строки)
перенесены из реального модуля импорта PROCODE CRM (tools/import_excel.py)
и адаптированы для CSV-файлов и библиотеки pandas.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pandas as pd
from sqlalchemy.exc import IntegrityError

from .. import db
from ..models import (
    ROW_DUPLICATE,
    ROW_ERROR,
    ROW_IMPORTED,
    ROW_SKIPPED,
    ROW_VALID,
    ROW_WARNING,
    SESSION_COMMITTED,
    SESSION_FAILED,
    SESSION_VALIDATED,
    DataRecord,
    DuplicateGroup,
    ImportRow,
    ImportSession,
    ValidationIssue,
)

REQUIRED_COLUMNS = ["Дата", "Клиент", "Сумма"]
OPTIONAL_COLUMNS = [
    "Телефон",
    "Email",
    "Статус",
    "Категория",
    "Менеджер",
    "Комментарий",
]
COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS
MAX_ROWS = 5000
MAX_AMOUNT = Decimal("1000000")
CONFIRMED_STATUSES = {"оплачено", "подтверждено", "paid", "да"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-zА-Яа-я]{2,}$")
CURRENCY_SUFFIX_RE = re.compile(r"(сом|kgs|₽|руб\.?)$", flags=re.IGNORECASE)


class CsvFormatError(ValueError):
    """Файл не удалось разобрать или в нём нет обязательных колонок."""


class AlreadyCommittedError(ValueError):
    """Попытка повторно подтвердить уже импортированную (или непроверенную) сессию."""


@dataclass
class RowResult:
    """Результат проверки одной строки CSV."""

    row_number: int
    raw: dict
    client_name: str = ""
    phone: str = ""
    email: str = ""
    operation_date: date | None = None
    amount: Decimal | None = None
    payment_status: str = ""
    category: str = ""
    manager: str = ""
    comment: str = ""
    row_hash: str = ""
    status: str = ROW_VALID
    issues: list[dict] = field(default_factory=list)
    duplicate_reason: str | None = None
    duplicate_of_row: int | None = None
    duplicate_of_record_id: int | None = None


def _issue(field_name: str, code: str, message: str, severity: str) -> dict:
    return {"field": field_name, "code": code, "message": message, "severity": severity}


def normalize_text(value: Any) -> str:
    """Убирает лишние пробелы и приводит значение к строке."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def normalize_phone(value: Any) -> str:
    """Оставляет только цифры номера телефона."""
    return re.sub(r"\D", "", str(value or ""))


def normalize_email(value: Any) -> str:
    return normalize_text(value).lower()


def _clean_amount_text(value: Any) -> str:
    """Готовит сумму к разбору: убирает пробелы, валюту и заменяет запятую на точку."""
    text = (
        normalize_text(value).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    )
    text = CURRENCY_SUFFIX_RE.sub("", text)
    return text.strip()


def parse_date(value: Any) -> date | None:
    """Разбирает дату в форматах ГГГГ-ММ-ДД, ДД.ММ.ГГГГ или ДД/ММ/ГГГГ."""
    text = normalize_text(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_amount(value: Any) -> Decimal | None:
    """Разбирает сумму в Decimal с точностью до двух знаков."""
    text = _clean_amount_text(value)
    if not text:
        return None
    try:
        amount = Decimal(text)
    except Exception:  # noqa: BLE001 — некорректная строка суммы
        return None
    if not amount.is_finite():
        return None
    return amount.quantize(Decimal("0.01"))


def compute_row_hash(values: dict) -> str:
    """SHA-256 от нормализованных бизнес-полей строки.

    Комментарий и менеджер в хэш не входят: две строки, отличающиеся только
    свободным текстом, считаются одним и тем же фактом (дубликатом).
    """
    amount = values.get("amount")
    amount_text = f"{amount:.2f}" if isinstance(amount, Decimal) else ""
    op_date = values.get("operation_date")
    date_text = op_date.isoformat() if op_date else ""
    parts = [
        date_text,
        normalize_text(values.get("client_name", "")).casefold(),
        normalize_phone(values.get("phone", "")),
        normalize_email(values.get("email", "")),
        amount_text,
        normalize_text(values.get("payment_status", "")).casefold(),
        normalize_text(values.get("category", "")).casefold(),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def parse_csv(content: bytes) -> pd.DataFrame:
    """Читает CSV через pandas: определяет кодировку, разделитель и проверяет колонки."""
    if not content or not content.strip():
        raise CsvFormatError("Файл пустой.")

    text: str | None = None
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise CsvFormatError("Не удалось определить кодировку файла (ожидается UTF-8).")

    try:
        df = pd.read_csv(
            io.StringIO(text),
            dtype=str,
            keep_default_na=False,
            sep=None,
            engine="python",
        )
    except Exception as exc:  # noqa: BLE001 — pandas бросает разные типы ошибок
        raise CsvFormatError(f"Не удалось разобрать CSV: {exc}") from exc

    df.columns = [str(c).strip() for c in df.columns]
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise CsvFormatError(
            "В файле нет обязательных колонок: " + ", ".join(missing) + "."
        )

    for col in OPTIONAL_COLUMNS:
        if col not in df.columns:
            df[col] = ""

    if len(df) == 0:
        raise CsvFormatError("Файл не содержит ни одной строки данных.")
    if len(df) > MAX_ROWS:
        raise CsvFormatError(f"Слишком много строк: {len(df)} (максимум {MAX_ROWS}).")

    return df[COLUMNS].fillna("")


def validate_dataframe(
    df: pd.DataFrame,
    existing_hashes: dict[str, int] | None = None,
    today: date | None = None,
) -> list[RowResult]:
    """Проверяет строки DataFrame и находит дубликаты внутри файла и в базе.

    existing_hashes — словарь {row_hash: id записи DataRecord} для поиска дубликатов в БД.
    """
    existing_hashes = existing_hashes or {}
    today = today or date.today()
    work = df.reset_index(drop=True)

    # Пакетный разбор дат и сумм средствами pandas (векторизованно, без циклов по строкам).
    # Форматы задаются явно: иначе pandas с dayfirst=True трактует «2026-06-11» как 6 ноября.
    date_texts = work["Дата"].map(normalize_text)
    parsed_dates = pd.to_datetime(date_texts, format="%Y-%m-%d", errors="coerce")
    parsed_dates = parsed_dates.fillna(
        pd.to_datetime(date_texts, format="%d.%m.%Y", errors="coerce")
    )
    parsed_dates = parsed_dates.fillna(
        pd.to_datetime(date_texts, format="%d/%m/%Y", errors="coerce")
    )
    amount_texts = work["Сумма"].map(_clean_amount_text)
    parsed_amounts = pd.to_numeric(amount_texts.replace("", None), errors="coerce")

    results: list[RowResult] = []
    seen_hashes: dict[str, int] = {}

    for idx, raw in work.iterrows():
        row_number = int(idx) + 2  # строка 1 — заголовок CSV
        raw_dict = {col: str(raw[col]) for col in COLUMNS}
        res = RowResult(row_number=row_number, raw=raw_dict)
        issues: list[dict] = []

        res.client_name = normalize_text(raw["Клиент"])
        res.phone = normalize_phone(raw["Телефон"])
        res.email = normalize_email(raw["Email"])
        res.payment_status = normalize_text(raw["Статус"])
        res.category = normalize_text(raw["Категория"])
        res.manager = normalize_text(raw["Менеджер"])
        res.comment = normalize_text(raw["Комментарий"])

        # 1. Дата
        dt_raw = date_texts.iloc[idx]
        dt_val = parsed_dates.iloc[idx]
        if not dt_raw:
            issues.append(_issue("Дата", "date_missing", "Не указана дата", "error"))
        elif pd.isna(dt_val):
            issues.append(_issue("Дата", "date_invalid", "Дата не распознана", "error"))
        else:
            res.operation_date = dt_val.date()
            if res.operation_date > today:
                issues.append(
                    _issue(
                        "Дата",
                        "date_future",
                        "Будущая дата: проверьте, оплата это или бронь",
                        "warning",
                    )
                )

        # 2. Клиент
        if not res.client_name:
            issues.append(
                _issue("Клиент", "client_missing", "Клиент без имени", "error")
            )

        # 3. Сумма
        amt_raw = amount_texts.iloc[idx]
        amt_val = parsed_amounts.iloc[idx]
        if not amt_raw:
            issues.append(
                _issue("Сумма", "amount_missing", "Сумма отсутствует", "error")
            )
        elif pd.isna(amt_val):
            issues.append(
                _issue("Сумма", "amount_invalid", "Сумма не является числом", "error")
            )
        else:
            res.amount = Decimal(str(round(float(amt_val), 2))).quantize(
                Decimal("0.01")
            )
            if res.amount <= 0:
                issues.append(
                    _issue(
                        "Сумма",
                        "amount_non_positive",
                        "Сумма должна быть больше нуля",
                        "error",
                    )
                )
            elif res.amount > MAX_AMOUNT:
                issues.append(
                    _issue(
                        "Сумма",
                        "amount_anomaly",
                        f"Сумма больше {MAX_AMOUNT:,.0f} сом — проверьте вручную".replace(
                            ",", " "
                        ),
                        "warning",
                    )
                )

        # 4. Статус оплаты
        status_folded = res.payment_status.casefold()
        if not status_folded:
            issues.append(
                _issue(
                    "Статус",
                    "payment_status_missing",
                    "Статус оплаты не указан",
                    "warning",
                )
            )
        elif status_folded not in CONFIRMED_STATUSES:
            issues.append(
                _issue(
                    "Статус",
                    "payment_unconfirmed",
                    f"Оплата не подтверждена (статус «{res.payment_status}»)",
                    "warning",
                )
            )

        # 5. Телефон
        if res.phone and not (9 <= len(res.phone) <= 15):
            issues.append(
                _issue(
                    "Телефон",
                    "phone_invalid",
                    "Телефон не распознан: ожидается 9–15 цифр",
                    "warning",
                )
            )

        # 6. Email
        if res.email and not EMAIL_RE.match(res.email):
            issues.append(
                _issue("Email", "email_invalid", "Email указан с ошибкой", "warning")
            )

        res.row_hash = compute_row_hash(
            {
                "operation_date": res.operation_date,
                "client_name": res.client_name,
                "phone": res.phone,
                "email": res.email,
                "amount": res.amount,
                "payment_status": res.payment_status,
                "category": res.category,
            }
        )

        has_error = any(i["severity"] == "error" for i in issues)
        if has_error:
            res.status = ROW_ERROR
        elif res.row_hash in seen_hashes:
            res.status = ROW_DUPLICATE
            res.duplicate_reason = "file"
            res.duplicate_of_row = seen_hashes[res.row_hash]
            issues.append(
                _issue(
                    "Строка",
                    "duplicate_in_file",
                    f"Дубликат строки {seen_hashes[res.row_hash]} внутри файла",
                    "duplicate",
                )
            )
        elif res.row_hash in existing_hashes:
            res.status = ROW_DUPLICATE
            res.duplicate_reason = "database"
            res.duplicate_of_record_id = existing_hashes[res.row_hash]
            issues.append(
                _issue(
                    "Строка",
                    "duplicate_in_db",
                    "Такая запись уже есть в базе данных (дубликат)",
                    "duplicate",
                )
            )
        else:
            seen_hashes[res.row_hash] = row_number
            res.status = ROW_WARNING if issues else ROW_VALID

        res.issues = issues
        results.append(res)

    return results


def validate_upload(
    filename: str, content: bytes, user, today: date | None = None
) -> ImportSession:
    """Создаёт сессию импорта, проверяет файл и сохраняет строки, замечания и дубликаты."""
    filename = normalize_text(filename or "upload.csv")[:255] or "upload.csv"
    checksum = hashlib.sha256(content or b"").hexdigest()
    session = ImportSession(
        filename=filename, checksum=checksum, created_by=user.id, status="draft"
    )
    db.session.add(session)
    db.session.flush()

    try:
        df = parse_csv(content)
    except CsvFormatError as exc:
        session.status = SESSION_FAILED
        session.error_message = str(exc)
        db.session.commit()
        return session

    existing_hashes = {
        row_hash: rec_id
        for row_hash, rec_id in db.session.query(
            DataRecord.row_hash, DataRecord.id
        ).all()
    }
    results = validate_dataframe(df, existing_hashes=existing_hashes, today=today)

    for res in results:
        row = ImportRow(
            session_id=session.id,
            row_number=res.row_number,
            raw_data=json.dumps(res.raw, ensure_ascii=False),
            client_name=res.client_name,
            phone=res.phone,
            email=res.email,
            operation_date=res.operation_date,
            amount=res.amount,
            payment_status=res.payment_status,
            category=res.category,
            manager=res.manager,
            comment=res.comment,
            row_hash=res.row_hash,
            status=res.status,
        )
        db.session.add(row)
        db.session.flush()
        for issue in res.issues:
            db.session.add(
                ValidationIssue(
                    row_id=row.id,
                    field=issue["field"],
                    code=issue["code"],
                    message=issue["message"],
                    severity=issue["severity"],
                )
            )
        if res.status == ROW_DUPLICATE:
            db.session.add(
                DuplicateGroup(
                    session_id=session.id,
                    row_id=row.id,
                    row_hash=res.row_hash,
                    reason=res.duplicate_reason or "file",
                    existing_row_number=res.duplicate_of_row,
                    existing_record_id=res.duplicate_of_record_id,
                )
            )

    counts = pd.Series([r.status for r in results]).value_counts().to_dict()
    session.total_rows = len(results)
    session.valid_rows = int(counts.get(ROW_VALID, 0))
    session.warning_rows = int(counts.get(ROW_WARNING, 0))
    session.error_rows = int(counts.get(ROW_ERROR, 0))
    session.duplicate_rows = int(counts.get(ROW_DUPLICATE, 0))
    session.imported_rows = 0
    session.status = SESSION_VALIDATED
    session.validated_at = datetime.now(timezone.utc)
    db.session.commit()
    return session


def commit_session(session: ImportSession) -> dict:
    """Импортирует корректные строки сессии в таблицу data_records.

    Строки со статусом valid/warning переносятся в реестр; дубликаты и строки
    с ошибками пропускаются. Уникальный row_hash в data_records гарантирует
    идемпотентность даже при повторном/параллельном подтверждении.
    """
    if session.status == SESSION_COMMITTED:
        raise AlreadyCommittedError("Импорт по этой сессии уже подтверждён ранее.")
    if session.status != SESSION_VALIDATED:
        raise AlreadyCommittedError("Импортировать можно только проверенную сессию.")

    imported = 0
    skipped = 0
    existing_hashes = {
        row_hash for (row_hash,) in db.session.query(DataRecord.row_hash).all()
    }

    for row in session.rows:
        if row.status not in (ROW_VALID, ROW_WARNING):
            continue
        if row.row_hash in existing_hashes:
            row.status = ROW_SKIPPED
            skipped += 1
            continue
        record = DataRecord(
            session_id=session.id,
            row_number=row.row_number,
            client_name=row.client_name,
            phone=row.phone,
            email=row.email,
            operation_date=row.operation_date,
            amount=row.amount,
            payment_status=row.payment_status,
            category=row.category,
            manager=row.manager,
            comment=row.comment,
            row_hash=row.row_hash,
        )
        try:
            with db.session.begin_nested():
                db.session.add(record)
                db.session.flush()
        except IntegrityError:
            row.status = ROW_SKIPPED
            skipped += 1
            continue
        existing_hashes.add(row.row_hash)
        row.status = ROW_IMPORTED
        imported += 1

    session.imported_rows = imported
    session.status = SESSION_COMMITTED
    session.committed_at = datetime.now(timezone.utc)
    db.session.commit()
    return {"imported_rows": imported, "skipped_rows": skipped}
