"""Тесты сервисного слоя: разбор значений, хэширование, pandas-валидация, идемпотентность."""

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from conftest import csv_file, make_csv, upload

from import_quality import db
from import_quality.models import (
    ROW_DUPLICATE,
    ROW_ERROR,
    ROW_SKIPPED,
    ROW_VALID,
    ROW_WARNING,
    DataRecord,
    ImportSession,
)
from import_quality.services.validator import (
    CsvFormatError,
    AlreadyCommittedError,
    commit_session,
    compute_row_hash,
    parse_amount,
    parse_csv,
    parse_date,
    validate_dataframe,
    validate_upload,
)


def test_parse_date_supports_three_formats_and_rejects_garbage():
    assert parse_date("2026-06-01") == date(2026, 6, 1)
    assert parse_date("01.06.2026") == date(2026, 6, 1)
    assert parse_date("01/06/2026") == date(2026, 6, 1)
    assert parse_date("") is None
    assert parse_date("31.02.2026") is None
    assert parse_date("завтра") is None


def test_parse_amount_cleans_spaces_comma_and_currency():
    assert parse_amount("3000") == Decimal("3000.00")
    assert parse_amount("3 500,50") == Decimal("3500.50")
    assert parse_amount("1 200,00 сом") == Decimal("1200.00")
    assert parse_amount("abc") is None
    assert parse_amount("") is None


def test_row_hash_ignores_comment_and_manager_but_not_amount():
    base = {
        "operation_date": date(2026, 7, 1),
        "client_name": "Айбек Осмонов",
        "phone": "+996 (702) 11-12-22",
        "email": "AIBEK@example.kg",
        "amount": Decimal("3500.00"),
        "payment_status": "Оплачено",
        "category": "Аренда зала",
    }
    same = dict(
        base,
        comment="другой комментарий",
        manager="Другой менеджер",
        phone="996702111222",
    )
    other = dict(base, amount=Decimal("3500.01"))
    assert compute_row_hash(base) == compute_row_hash(same)
    assert compute_row_hash(base) != compute_row_hash(other)


def test_parse_csv_reads_cp1251_and_requires_columns():
    content = "Дата;Клиент;Сумма\n01.06.2026;Иван;1000\n".encode("cp1251")
    df = parse_csv(content)
    assert list(df["Клиент"]) == ["Иван"]
    assert "Телефон" in df.columns  # необязательные колонки добавляются пустыми

    with pytest.raises(CsvFormatError, match="обязательных колонок"):
        parse_csv("Дата,Клиент\n2026-06-01,Иван\n".encode("utf-8"))
    with pytest.raises(CsvFormatError, match="пустой"):
        parse_csv(b"   ")


def test_validate_dataframe_assigns_statuses():
    df = pd.DataFrame(
        [
            {
                "Дата": "2026-06-11",
                "Клиент": "Иван",
                "Сумма": "1000",
                "Телефон": "",
                "Email": "",
                "Статус": "Оплачено",
                "Категория": "",
                "Менеджер": "",
                "Комментарий": "",
            },
            {
                "Дата": "2026-06-02",
                "Клиент": "Пётр",
                "Сумма": "0",
                "Телефон": "",
                "Email": "",
                "Статус": "Оплачено",
                "Категория": "",
                "Менеджер": "",
                "Комментарий": "",
            },
            {
                "Дата": "05.10.2026",
                "Клиент": "Анна",
                "Сумма": "500",
                "Телефон": "",
                "Email": "",
                "Статус": "Ожидает",
                "Категория": "",
                "Менеджер": "",
                "Комментарий": "",
            },
            {
                "Дата": "2026-06-11",
                "Клиент": "Иван",
                "Сумма": "1000",
                "Телефон": "",
                "Email": "",
                "Статус": "Оплачено",
                "Категория": "",
                "Менеджер": "",
                "Комментарий": "",
            },
        ]
    )
    results = validate_dataframe(df, today=date(2026, 12, 20))
    assert [r.status for r in results] == [
        ROW_VALID,
        ROW_ERROR,
        ROW_WARNING,
        ROW_DUPLICATE,
    ]
    # ISO-дата не переворачивается: 2026-06-11 — это 11 июня, а не 6 ноября
    assert results[0].operation_date == date(2026, 6, 11)
    assert results[2].operation_date == date(2026, 10, 5)
    assert results[3].duplicate_reason == "file"
    assert results[3].duplicate_of_row == 2


def test_second_commit_skips_rows_that_became_duplicates(app):
    """Две сессии проверены до импорта: вторая при подтверждении пропускает уже внесённые строки."""
    with app.app_context():
        from import_quality.models import User

        admin = User.query.filter_by(username="admin").first()
        first = validate_upload(
            "clean.csv",
            csv_file("operations_clean.csv").read(),
            admin,
            today=date(2026, 12, 20),
        )
        second = validate_upload(
            "clean.csv",
            csv_file("operations_clean.csv").read(),
            admin,
            today=date(2026, 12, 20),
        )
        assert first.valid_rows == 12 and second.valid_rows == 12

        assert commit_session(first) == {"imported_rows": 12, "skipped_rows": 0}
        assert commit_session(second) == {"imported_rows": 0, "skipped_rows": 12}
        assert second.imported_rows == 0
        assert DataRecord.query.count() == 12
        assert {row.status for row in second.rows} == {ROW_SKIPPED}

        with pytest.raises(AlreadyCommittedError):
            commit_session(second)


def test_failed_file_creates_failed_session(app):
    with app.app_context():
        from import_quality.models import User

        admin = User.query.filter_by(username="admin").first()
        session = validate_upload("broken.csv", b"foo,bar\n1,2\n", admin)
        assert session.status == "failed"
        assert "обязательных колонок" in session.error_message
        assert ImportSession.query.count() == 1


def test_commit_requires_validated_session(app):
    with app.app_context():
        from import_quality.models import User

        admin = User.query.filter_by(username="admin").first()
        session = validate_upload("broken.csv", b"foo,bar\n1,2\n", admin)
        with pytest.raises(AlreadyCommittedError):
            commit_session(session)
