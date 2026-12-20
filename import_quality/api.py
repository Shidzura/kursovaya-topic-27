"""JSON API: проверка и импорт CSV, список импортов, отчёт о качестве, реестр записей."""

from __future__ import annotations

from functools import wraps

from flask import Blueprint, jsonify, request
from flask_login import current_user

from . import db
from .models import (
    ROLE_ADMIN,
    ROLES,
    SESSION_FAILED,
    DataRecord,
    ImportSession,
    User,
)
from .services.reports import build_report, session_summary
from .services.validator import AlreadyCommittedError, commit_session, validate_upload

api_bp = Blueprint("api", __name__, url_prefix="/api")


def api_login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return jsonify(ok=False, error="Требуется вход в систему"), 401
        return view(*args, **kwargs)

    return wrapper


def api_admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return jsonify(ok=False, error="Требуется вход в систему"), 401
        if current_user.role != ROLE_ADMIN:
            return (
                jsonify(
                    ok=False,
                    error="Недостаточно прав: действие доступно только администратору",
                ),
                403,
            )
        return view(*args, **kwargs)

    return wrapper


@api_bp.get("/health")
def health():
    return jsonify(ok=True, service="import-quality", status="ok")


@api_bp.get("/csrf")
@api_login_required
def api_csrf():
    """Возвращает CSRF-токен для последующих POST-запросов из JavaScript или curl."""
    from flask_wtf.csrf import generate_csrf

    return jsonify(ok=True, csrf_token=generate_csrf())


@api_bp.post("/import/validate")
@api_login_required
def api_validate():
    """Загружает CSV-файл, проверяет его и возвращает сводку и предпросмотр."""
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify(ok=False, error="Файл не передан (ожидается поле file)"), 400
    if not file.filename.lower().endswith(".csv"):
        return jsonify(ok=False, error="Ожидается файл с расширением .csv"), 400

    session = validate_upload(file.filename, file.read(), current_user)
    if session.status == SESSION_FAILED:
        return (
            jsonify(
                ok=False,
                error=session.error_message,
                session_id=session.id,
                status=session.status,
            ),
            422,
        )

    report = build_report(session, preview_limit=20)
    return (
        jsonify(
            ok=True,
            session_id=session.id,
            status=session.status,
            summary=report["session"],
            issues=report["issues"],
            duplicates=report["duplicates"],
            preview=report["rows"],
        ),
        201,
    )


@api_bp.post("/import/commit")
@api_admin_required
def api_commit():
    """Подтверждает импорт проверенной сессии (только администратор)."""
    data = request.get_json(silent=True) or {}
    try:
        session_id = int(data.get("session_id"))
    except (TypeError, ValueError):
        return (
            jsonify(
                ok=False, error="Поле session_id обязательно и должно быть целым числом"
            ),
            400,
        )

    session = db.session.get(ImportSession, session_id)
    if session is None:
        return jsonify(ok=False, error="Сессия импорта не найдена"), 404
    try:
        result = commit_session(session)
    except AlreadyCommittedError as exc:
        return jsonify(ok=False, error=str(exc), status=session.status), 409

    return jsonify(
        ok=True,
        session_id=session.id,
        status=session.status,
        imported_rows=result["imported_rows"],
        skipped_rows=result["skipped_rows"],
    )


@api_bp.get("/imports")
@api_login_required
def api_imports():
    sessions = ImportSession.query.order_by(
        ImportSession.created_at.desc(), ImportSession.id.desc()
    ).all()
    return jsonify(ok=True, items=[session_summary(s) for s in sessions])


@api_bp.get("/imports/<int:session_id>/report")
@api_login_required
def api_report(session_id: int):
    session = db.session.get(ImportSession, session_id)
    if session is None:
        return jsonify(ok=False, error="Сессия импорта не найдена"), 404
    report = build_report(session, preview_limit=100)
    return jsonify(ok=True, **report)


@api_bp.get("/records")
@api_login_required
def api_records():
    limit = min(max(request.args.get("limit", default=100, type=int), 1), 500)
    query = DataRecord.query.order_by(DataRecord.id.desc())
    total = query.count()
    items = [
        {
            "id": r.id,
            "session_id": r.session_id,
            "row_number": r.row_number,
            "client_name": r.client_name,
            "phone": r.phone,
            "email": r.email,
            "operation_date": r.operation_date.isoformat() if r.operation_date else "",
            "amount": f"{r.amount:.2f}" if r.amount is not None else "",
            "payment_status": r.payment_status,
            "category": r.category,
            "manager": r.manager,
            "comment": r.comment,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in query.limit(limit).all()
    ]
    return jsonify(ok=True, total=total, items=items)


@api_bp.get("/admin/users")
@api_admin_required
def api_users():
    users = User.query.order_by(User.id).all()
    return jsonify(
        ok=True,
        items=[
            {
                "id": u.id,
                "username": u.username,
                "email": u.email,
                "role": u.role,
                "role_title": u.role_title,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in users
        ],
    )


@api_bp.post("/admin/users/<int:user_id>/role")
@api_admin_required
def api_change_role(user_id: int):
    data = request.get_json(silent=True) or {}
    role = data.get("role")
    if role not in ROLES:
        return (
            jsonify(ok=False, error="Недопустимая роль. Допустимо: admin, analyst"),
            400,
        )
    user = db.session.get(User, user_id)
    if user is None:
        return jsonify(ok=False, error="Пользователь не найден"), 404
    if user.id == current_user.id:
        return (
            jsonify(ok=False, error="Нельзя изменить роль собственной учётной записи"),
            400,
        )
    user.role = role
    db.session.commit()
    return jsonify(
        ok=True,
        user_id=user.id,
        username=user.username,
        role=user.role,
        role_title=user.role_title,
    )
