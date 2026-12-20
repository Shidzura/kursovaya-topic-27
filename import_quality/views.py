"""HTML-маршруты приложения: дашборд, загрузка, предпросмотр, импорт, отчёт."""

from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from . import db
from .models import (
    ROLE_TITLES,
    ROLES,
    SESSION_COMMITTED,
    SESSION_FAILED,
    DataRecord,
    DuplicateGroup,
    ImportSession,
    User,
)
from .services.reports import build_report, records_summary
from .services.validator import (
    EMAIL_RE,
    AlreadyCommittedError,
    commit_session,
    compute_row_hash,
    normalize_email,
    normalize_phone,
    normalize_text,
    parse_amount,
    parse_date,
    validate_upload,
)

main_bp = Blueprint("main", __name__)

SAMPLE_FILES = ("operations_clean.csv", "operations_problems.csv")


def _preview_limit() -> int:
    return int(current_app.config.get("PREVIEW_LIMIT", 100))


@main_bp.get("/")
def index():
    recent = []
    stats = {"sessions": 0, "rows": 0, "problems": 0, "imported": 0, "records": 0}
    if current_user.is_authenticated:
        recent = (
            ImportSession.query.order_by(
                ImportSession.created_at.desc(), ImportSession.id.desc()
            )
            .limit(5)
            .all()
        )
        totals = db.session.query(
            func.count(ImportSession.id),
            func.coalesce(func.sum(ImportSession.total_rows), 0),
            func.coalesce(
                func.sum(ImportSession.error_rows + ImportSession.duplicate_rows), 0
            ),
            func.coalesce(func.sum(ImportSession.imported_rows), 0),
        ).one()
        stats.update(
            sessions=int(totals[0]),
            rows=int(totals[1]),
            problems=int(totals[2]),
            imported=int(totals[3]),
            records=records_summary()["total"],
        )
    return render_template("index.html", recent=recent, stats=stats)


@main_bp.post("/imports/upload")
@login_required
def upload():
    file = request.files.get("file")
    if file is None or not file.filename:
        flash("Выберите CSV-файл для загрузки.", "warning")
        return redirect(url_for("main.index"))
    if not file.filename.lower().endswith(".csv"):
        flash("Ожидается файл с расширением .csv.", "danger")
        return redirect(url_for("main.index"))

    session = validate_upload(file.filename, file.read(), current_user)
    if session.status == SESSION_FAILED:
        flash(
            f"Файл «{session.filename}» не прошёл проверку формата: {session.error_message}",
            "danger",
        )
        return redirect(url_for("main.index"))

    flash(
        f"Файл «{session.filename}» проверен: строк — {session.total_rows}, корректных — {session.valid_rows}, "
        f"с предупреждениями — {session.warning_rows}, ошибок — {session.error_rows}, "
        f"дубликатов — {session.duplicate_rows}.",
        "success",
    )
    return redirect(url_for("main.preview", session_id=session.id))


@main_bp.get("/imports")
@login_required
def imports_list():
    sessions = ImportSession.query.order_by(
        ImportSession.created_at.desc(), ImportSession.id.desc()
    ).all()
    return render_template("imports/list.html", sessions=sessions)


@main_bp.get("/imports/<int:session_id>")
@login_required
def preview(session_id: int):
    session = db.session.get(ImportSession, session_id) or abort(404)
    report = build_report(session, preview_limit=_preview_limit())
    return render_template(
        "imports/preview.html",
        session=session,
        report=report,
        preview_limit=_preview_limit(),
    )


@main_bp.post("/imports/<int:session_id>/commit")
@login_required
def commit_import(session_id: int):
    if not current_user.is_admin:
        abort(403)
    session = db.session.get(ImportSession, session_id) or abort(404)
    try:
        result = commit_session(session)
    except AlreadyCommittedError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("main.preview", session_id=session.id))
    flash(
        f"Импорт подтверждён: добавлено записей — {result['imported_rows']}, "
        f"пропущено дубликатов — {result['skipped_rows']}.",
        "success",
    )
    return redirect(url_for("main.report", session_id=session.id))


@main_bp.post("/imports/<int:session_id>/delete")
@login_required
def delete_import(session_id: int):
    if not current_user.is_admin:
        abort(403)
    session = db.session.get(ImportSession, session_id) or abort(404)
    if session.status == SESSION_COMMITTED:
        flash(
            "Нельзя удалить сессию, по которой уже выполнен импорт записей.", "warning"
        )
        return redirect(url_for("main.preview", session_id=session.id))
    filename = session.filename
    db.session.delete(session)
    db.session.commit()
    flash(f"Сессия импорта «{filename}» удалена.", "info")
    return redirect(url_for("main.imports_list"))


@main_bp.get("/imports/<int:session_id>/report")
@login_required
def report(session_id: int):
    session = db.session.get(ImportSession, session_id) or abort(404)
    data = build_report(session, preview_limit=_preview_limit())
    report_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return render_template(
        "imports/report.html", session=session, report=data, report_json=report_json
    )


@main_bp.get("/imports/<int:session_id>/errors.csv")
@login_required
def export_errors(session_id: int):
    session = db.session.get(ImportSession, session_id) or abort(404)
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(
        [
            "Строка",
            "Статус",
            "Замечания",
            "Дата",
            "Клиент",
            "Телефон",
            "Email",
            "Сумма",
            "Статус оплаты",
            "Категория",
            "Менеджер",
            "Комментарий",
        ]
    )
    for row in session.rows:
        if not row.issues:
            continue
        writer.writerow(
            [
                row.row_number,
                row.status_title,
                row.issues_text,
                row.operation_date.isoformat() if row.operation_date else "",
                row.client_name,
                row.phone,
                row.email,
                f"{row.amount:.2f}" if row.amount is not None else "",
                row.payment_status,
                row.category,
                row.manager,
                row.comment,
            ]
        )
    data = "\ufeff" + out.getvalue()
    return Response(
        data,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="errors_session_{session.id}.csv"'
        },
    )


@main_bp.get("/sample-data/<path:filename>")
@login_required
def sample_data(filename: str):
    if filename not in SAMPLE_FILES:
        abort(404)
    base = Path(current_app.root_path).parent / "sample_data"
    return send_from_directory(base, filename, as_attachment=True)


@main_bp.get("/admin/users")
@login_required
def admin_users():
    if not current_user.is_admin:
        abort(403)
    users = User.query.order_by(User.id).all()
    return render_template("admin_users.html", users=users)


@main_bp.post("/admin/users/<int:user_id>/role")
@login_required
def change_role(user_id: int):
    if not current_user.is_admin:
        abort(403)
    user = db.session.get(User, user_id) or abort(404)
    role = request.form.get("role", "")
    if role not in ROLES:
        flash("Недопустимая роль.", "danger")
    elif user.id == current_user.id:
        flash("Нельзя изменить роль собственной учётной записи.", "warning")
    else:
        user.role = role
        db.session.commit()
        flash(
            f"Роль пользователя {user.username} изменена на «{ROLE_TITLES[role]}».",
            "success",
        )
    return redirect(url_for("main.admin_users"))


@main_bp.post("/admin/users/<int:user_id>/delete")
@login_required
def delete_user(user_id: int):
    if not current_user.is_admin:
        abort(403)
    user = db.session.get(User, user_id) or abort(404)
    if user.id == current_user.id:
        flash("Нельзя удалить собственную учётную запись.", "warning")
    elif user.sessions.count() > 0:
        flash(
            f"Пользователя {user.username} нельзя удалить: за ним числятся сессии импорта. "
            "Сначала передайте их другому администратору или удалите сессии.",
            "warning",
        )
    else:
        username = user.username
        db.session.delete(user)
        db.session.commit()
        flash(f"Пользователь {username} удалён.", "info")
    return redirect(url_for("main.admin_users"))


@main_bp.get("/records")
@login_required
def records():
    q = normalize_text(request.args.get("q", ""))[:100]
    page = max(1, request.args.get("page", default=1, type=int))
    per_page = 20

    query = DataRecord.query
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                DataRecord.client_name.ilike(like),
                DataRecord.phone.ilike(like),
                DataRecord.email.ilike(like),
                DataRecord.manager.ilike(like),
                DataRecord.category.ilike(like),
            )
        )
    total = query.count()
    pages = max(1, math.ceil(total / per_page))
    page = min(page, pages)
    items = (
        query.order_by(DataRecord.id.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )

    amount = (
        query.with_entities(func.coalesce(func.sum(DataRecord.amount), 0)).scalar() or 0
    )
    summary = {"total": total, "amount": f"{float(amount):.2f}"}
    return render_template(
        "records/list.html",
        records=items,
        total=total,
        summary=summary,
        q=q,
        page=page,
        pages=pages,
    )


def _record_form(record: DataRecord | None = None) -> dict:
    if record is None:
        return {
            "client_name": "",
            "operation_date": "",
            "amount": "",
            "payment_status": "",
            "phone": "",
            "email": "",
            "category": "",
            "manager": "",
            "comment": "",
        }
    return {
        "client_name": record.client_name,
        "operation_date": (
            record.operation_date.isoformat() if record.operation_date else ""
        ),
        "amount": f"{record.amount:.2f}" if record.amount is not None else "",
        "payment_status": record.payment_status,
        "phone": record.phone,
        "email": record.email,
        "category": record.category,
        "manager": record.manager,
        "comment": record.comment,
    }


@main_bp.route("/records/<int:record_id>/edit", methods=["GET", "POST"])
@login_required
def edit_record(record_id: int):
    if not current_user.is_admin:
        abort(403)
    record = db.session.get(DataRecord, record_id) or abort(404)

    if request.method == "POST":
        form = {key: request.form.get(key, "") for key in _record_form()}
        errors: list[str] = []

        client_name = normalize_text(form["client_name"])
        if not client_name:
            errors.append("Укажите имя клиента.")
        elif len(client_name) > 200:
            errors.append("Имя клиента не должно превышать 200 символов.")

        operation_date = parse_date(form["operation_date"])
        if operation_date is None:
            errors.append("Укажите корректную дату операции.")

        amount = parse_amount(form["amount"])
        if amount is None:
            errors.append("Сумма должна быть числом.")
        elif amount <= 0:
            errors.append("Сумма должна быть больше нуля.")

        phone = normalize_phone(form["phone"])
        if phone and not (9 <= len(phone) <= 15):
            errors.append("Телефон не распознан: ожидается 9–15 цифр.")

        email = normalize_email(form["email"])
        if email and not EMAIL_RE.match(email):
            errors.append("Email указан с ошибкой.")

        payment_status = normalize_text(form["payment_status"])
        category = normalize_text(form["category"])
        manager = normalize_text(form["manager"])
        comment = normalize_text(form["comment"])

        new_hash = ""
        if not errors:
            new_hash = compute_row_hash(
                {
                    "operation_date": operation_date,
                    "client_name": client_name,
                    "phone": phone,
                    "email": email,
                    "amount": amount,
                    "payment_status": payment_status,
                    "category": category,
                }
            )
            duplicate = DataRecord.query.filter(
                DataRecord.row_hash == new_hash, DataRecord.id != record.id
            ).first()
            if duplicate is not None:
                errors.append(
                    f"Такая запись уже есть в реестре (№{duplicate.id}) — исправление создаст дубликат."
                )

        if errors:
            for message in errors:
                flash(message, "danger")
            return render_template("records/edit.html", record=record, form=form), 400

        record.client_name = client_name
        record.operation_date = operation_date
        record.amount = amount
        record.payment_status = payment_status
        record.phone = phone
        record.email = email
        record.category = category
        record.manager = manager
        record.comment = comment
        record.row_hash = new_hash
        db.session.commit()
        flash(
            f"Запись №{record.id} обновлена, контрольная сумма пересчитана.", "success"
        )
        return redirect(url_for("main.records"))

    return render_template(
        "records/edit.html", record=record, form=_record_form(record)
    )


@main_bp.post("/records/<int:record_id>/delete")
@login_required
def delete_record(record_id: int):
    if not current_user.is_admin:
        abort(403)
    record = db.session.get(DataRecord, record_id) or abort(404)
    DuplicateGroup.query.filter_by(existing_record_id=record.id).update(
        {"existing_record_id": None}
    )
    db.session.delete(record)
    db.session.commit()
    flash(f"Запись №{record_id} удалена из реестра.", "info")
    return redirect(url_for("main.records"))
