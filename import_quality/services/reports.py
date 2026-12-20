"""Формирование сводок и отчётов о качестве импортированных данных."""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from .. import db
from ..models import (
    SEVERITY_TITLES,
    DataRecord,
    DuplicateGroup,
    ImportRow,
    ImportSession,
    ValidationIssue,
)


def _iso(dt):
    return dt.isoformat() if dt else None


def session_summary(session: ImportSession) -> dict:
    return {
        "id": session.id,
        "filename": session.filename,
        "checksum": session.checksum,
        "status": session.status,
        "status_title": session.status_title,
        "error_message": session.error_message,
        "author": session.author.username if session.author else "",
        "created_at": _iso(session.created_at),
        "validated_at": _iso(session.validated_at),
        "committed_at": _iso(session.committed_at),
        "total_rows": session.total_rows,
        "valid_rows": session.valid_rows,
        "warning_rows": session.warning_rows,
        "error_rows": session.error_rows,
        "duplicate_rows": session.duplicate_rows,
        "imported_rows": session.imported_rows,
        "importable_rows": session.importable_rows,
    }


def issue_stats(session_id: int) -> list[dict]:
    rows = (
        db.session.query(
            ValidationIssue.code,
            ValidationIssue.field,
            ValidationIssue.severity,
            func.count(ValidationIssue.id).label("cnt"),
            func.min(ValidationIssue.message).label("sample"),
        )
        .join(ImportRow, ValidationIssue.row_id == ImportRow.id)
        .filter(ImportRow.session_id == session_id)
        .group_by(ValidationIssue.code, ValidationIssue.field, ValidationIssue.severity)
        .order_by(func.count(ValidationIssue.id).desc(), ValidationIssue.code)
        .all()
    )
    return [
        {
            "code": r.code,
            "field": r.field,
            "severity": r.severity,
            "severity_title": SEVERITY_TITLES.get(r.severity, r.severity),
            "message": r.sample,
            "count": r.cnt,
        }
        for r in rows
    ]


def duplicates_list(session: ImportSession) -> list[dict]:
    groups = (
        DuplicateGroup.query.options(joinedload(DuplicateGroup.row))
        .filter_by(session_id=session.id)
        .order_by(DuplicateGroup.id)
        .all()
    )
    return [
        {
            "row_number": g.row.row_number,
            "client_name": g.row.client_name,
            "reason": g.reason,
            "reason_title": g.reason_title,
            "existing_row_number": g.existing_row_number,
            "existing_record_id": g.existing_record_id,
        }
        for g in groups
    ]


def rows_preview(session: ImportSession, limit: int = 100) -> list[dict]:
    rows = (
        ImportRow.query.options(joinedload(ImportRow.issues))
        .filter_by(session_id=session.id)
        .order_by(ImportRow.row_number)
        .limit(limit)
        .all()
    )
    return [
        {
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
            "status": r.status,
            "status_title": r.status_title,
            "issues": [
                {
                    "field": i.field,
                    "code": i.code,
                    "message": i.message,
                    "severity": i.severity,
                    "severity_title": i.severity_title,
                }
                for i in r.issues
            ],
        }
        for r in rows
    ]


def build_report(session: ImportSession, preview_limit: int = 100) -> dict:
    issues = issue_stats(session.id)
    return {
        "session": session_summary(session),
        "issues": issues,
        "issues_total": sum(i["count"] for i in issues),
        "duplicates": duplicates_list(session),
        "rows": rows_preview(session, preview_limit),
    }


def records_summary() -> dict:
    """Краткая сводка по реестру импортированных записей."""
    total, amount = db.session.query(
        func.count(DataRecord.id), func.coalesce(func.sum(DataRecord.amount), 0)
    ).one()
    return {"total": int(total), "amount": f"{float(amount):.2f}"}
