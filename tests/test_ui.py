"""Тесты HTML-интерфейса: дашборд, загрузка, предпросмотр, импорт, отчёт, реестр, пользователи."""

import io
import re

from conftest import csv_file, login, upload

from import_quality import db
from import_quality.models import DataRecord, ImportSession, User


def _upload_ui(client, name="operations_clean.csv"):
    return client.post(
        "/imports/upload",
        data={"file": (csv_file(name), name)},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def _session_id(app, filename="operations_clean.csv"):
    with app.app_context():
        return (
            ImportSession.query.filter_by(filename=filename)
            .order_by(ImportSession.id.desc())
            .first()
            .id
        )


def test_index_is_available_for_anonymous(client):
    response = client.get("/")
    text = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Система импорта и контроля качества данных" in text
    assert "Войти в систему" in text
    assert "Загрузка CSV" in text


def test_dashboard_after_login(client):
    login(client, "admin", "admin12345")
    text = client.get("/").get_data(as_text=True)
    assert "Загрузка CSV-файла" in text
    assert "operations_clean.csv" in text
    assert "admin" in text
    assert "Администратор" in text


def test_upload_preview_and_commit_ui(client, app):
    login(client, "admin", "admin12345")
    response = _upload_ui(client, "operations_clean.csv")
    text = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "operations_clean.csv" in text
    assert "Подтвердить импорт (12)" in text
    assert "Предварительный просмотр строк" in text

    session_id = _session_id(app)
    committed = client.post(f"/imports/{session_id}/commit", follow_redirects=True)
    text = committed.get_data(as_text=True)
    assert committed.status_code == 200
    assert "Отчёт о качестве данных" in text
    assert "Импорт подтверждён: добавлено записей — 12" in text
    assert 'id="report-data"' in text
    assert "chart.umd.min.js" in text

    preview = client.get(f"/imports/{session_id}").get_data(as_text=True)
    assert "Подтвердить импорт" not in preview  # сессия уже импортирована
    assert "Удалить" not in preview


def test_analyst_can_upload_but_cannot_commit_or_delete(client, app):
    login(client, "analyst", "analyst12345")
    text = _upload_ui(client, "operations_clean.csv").get_data(as_text=True)
    assert "operations_clean.csv" in text
    assert "Подтвердить импорт" not in text
    assert "Импорт подтверждает только администратор" in text

    session_id = _session_id(app)
    assert client.post(f"/imports/{session_id}/commit").status_code == 403
    assert client.post(f"/imports/{session_id}/delete").status_code == 403
    with app.app_context():
        assert db.session.get(ImportSession, session_id).status == "validated"


def test_admin_can_delete_draft_session(client, app):
    login(client, "admin", "admin12345")
    _upload_ui(client, "operations_clean.csv")
    session_id = _session_id(app)
    response = client.post(f"/imports/{session_id}/delete", follow_redirects=True)
    assert "удалена" in response.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(ImportSession, session_id) is None


def test_problems_report_and_export(client, app):
    login(client, "admin", "admin12345")
    _upload_ui(client, "operations_clean.csv")
    clean_id = _session_id(app)
    client.post(f"/imports/{clean_id}/commit")

    login(client, "analyst", "analyst12345")
    preview = _upload_ui(client, "operations_problems.csv").get_data(as_text=True)
    assert "Дубликат в файле" in preview
    assert "Дубликат в базе данных" in preview
    assert "Ошибка" in preview
    assert "Предупреждение" in preview

    problems_id = _session_id(app, "operations_problems.csv")
    report = client.get(f"/imports/{problems_id}/report").get_data(as_text=True)
    assert "Распределение строк по статусам" in report
    assert "Частота замечаний по кодам" in report

    export = client.get(f"/imports/{problems_id}/errors.csv")
    assert export.status_code == 200
    assert export.mimetype == "text/csv"
    body = export.get_data().decode("utf-8-sig")
    assert body.startswith("Строка;Статус;Замечания")
    assert "Дубликат строки 2 внутри файла" in body
    assert "уже есть в базе данных" in body
    assert "Сумма не является числом" in body


def test_records_page_search_edit_and_delete(client, app):
    login(client, "admin", "admin12345")
    _upload_ui(client, "operations_clean.csv")
    session_id = _session_id(app)
    client.post(f"/imports/{session_id}/commit")

    page = client.get("/records").get_data(as_text=True)
    assert "Алтынай Асанова" in page
    assert "Всего: 12" in page

    found = client.get("/records?q=Алтынай").get_data(as_text=True)
    assert "Алтынай Асанова" in found
    assert "Сергей Иванов" not in found

    with app.app_context():
        record = DataRecord.query.filter_by(client_name="Сергей Иванов").first()
        record_id = record.id
        old_hash = record.row_hash

    edit_page = client.get(f"/records/{record_id}/edit")
    assert edit_page.status_code == 200
    assert "Редактирование записи" in edit_page.get_data(as_text=True)

    updated = client.post(
        f"/records/{record_id}/edit",
        data={
            "client_name": "Сергей Иванов (исправлено)",
            "operation_date": "2026-06-03",
            "amount": "720.00",
            "payment_status": "Оплачено",
            "phone": "996700222333",
            "email": "sergey@example.kg",
            "category": "Аренда зала",
            "manager": "Тилек",
            "comment": "Исправлено администратором",
        },
        follow_redirects=True,
    )
    assert "обновлена" in updated.get_data(as_text=True)
    with app.app_context():
        record = db.session.get(DataRecord, record_id)
        assert record.client_name == "Сергей Иванов (исправлено)"
        assert record.row_hash != old_hash

    invalid = client.post(
        f"/records/{record_id}/edit",
        data={"client_name": "", "operation_date": "bad", "amount": "-5"},
    )
    assert invalid.status_code == 400
    assert "Укажите имя клиента" in invalid.get_data(as_text=True)

    deleted = client.post(f"/records/{record_id}/delete", follow_redirects=True)
    assert "удалена из реестра" in deleted.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(DataRecord, record_id) is None


def test_edit_record_to_duplicate_is_rejected(client, app):
    login(client, "admin", "admin12345")
    _upload_ui(client, "operations_clean.csv")
    session_id = _session_id(app)
    client.post(f"/imports/{session_id}/commit")

    with app.app_context():
        first = DataRecord.query.order_by(DataRecord.id).first()
        second = DataRecord.query.order_by(DataRecord.id).offset(1).first()
        second_id = second.id
        payload = {
            "client_name": first.client_name,
            "operation_date": first.operation_date.isoformat(),
            "amount": f"{first.amount:.2f}",
            "payment_status": first.payment_status,
            "phone": first.phone,
            "email": first.email,
            "category": first.category,
            "manager": second.manager,
            "comment": "",
        }

    response = client.post(f"/records/{second_id}/edit", data=payload)
    assert response.status_code == 400
    assert "исправление создаст дубликат" in response.get_data(as_text=True)


def test_analyst_gets_403_on_admin_and_edit_routes(client, app):
    login(client, "analyst", "analyst12345")
    _upload_ui(client, "operations_clean.csv")
    session_id = _session_id(app)
    login(client, "admin", "admin12345")
    client.post(f"/imports/{session_id}/commit")
    with app.app_context():
        record_id = DataRecord.query.first().id

    login(client, "analyst", "analyst12345")
    assert client.get("/admin/users").status_code == 403
    assert (
        client.post("/admin/users/1/role", data={"role": "analyst"}).status_code == 403
    )
    assert client.get(f"/records/{record_id}/edit").status_code == 403
    assert client.post(f"/records/{record_id}/delete").status_code == 403


def test_admin_users_page_role_change_and_delete(client, app):
    login(client, "admin", "admin12345")
    page = client.get("/admin/users")
    text = page.get_data(as_text=True)
    assert page.status_code == 200
    assert "Управление пользователями" in text
    assert "analyst" in text

    changed = client.post(
        "/admin/users/2/role", data={"role": "admin"}, follow_redirects=True
    )
    assert "изменена на «Администратор»" in changed.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(User, 2).role == "admin"

    own = client.post(
        "/admin/users/1/role", data={"role": "analyst"}, follow_redirects=True
    )
    assert "Нельзя изменить роль собственной учётной записи" in own.get_data(
        as_text=True
    )

    # у пользователя без сессий удаление проходит, у admin с сессией — блокируется
    client.post("/admin/users/2/role", data={"role": "analyst"})
    _upload_ui(client, "operations_clean.csv")
    blocked = client.post("/admin/users/1/delete", follow_redirects=True)
    assert "Нельзя удалить собственную учётную запись" in blocked.get_data(as_text=True)

    with app.app_context():
        analyst = User(username="tempuser", email="temp@example.kg", role="analyst")
        analyst.set_password("password123")
        db.session.add(analyst)
        db.session.commit()
        temp_id = analyst.id
    removed = client.post(f"/admin/users/{temp_id}/delete", follow_redirects=True)
    assert "удалён" in removed.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(User, temp_id) is None


def test_sample_data_download_and_404_pages(client):
    login(client, "admin", "admin12345")
    sample = client.get("/sample-data/operations_clean.csv")
    assert sample.status_code == 200
    assert "Алтынай Асанова" in sample.get_data(as_text=True).replace("﻿", "")
    assert client.get("/sample-data/secret.txt").status_code == 404

    missing = client.get("/imports/9999")
    assert missing.status_code == 404
    assert "Страница не найдена" in missing.get_data(as_text=True)

    api_missing = client.get("/api/imports/9999/report")
    assert api_missing.status_code == 404
    assert api_missing.is_json
