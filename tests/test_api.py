"""Тесты JSON API: аутентификация, проверка, импорт, права ролей, отчёты, реестр."""

import io

from conftest import login, upload

from import_quality import create_app, db
from import_quality.models import ImportSession, User


def test_health_is_public(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.get_json() == {
        "ok": True,
        "service": "import-quality",
        "status": "ok",
    }


def test_api_requires_authentication(client):
    assert client.get("/api/imports").status_code == 401
    assert client.get("/api/records").status_code == 401
    assert client.get("/api/admin/users").status_code == 401
    assert client.post("/api/import/commit", json={"session_id": 1}).status_code == 401
    assert client.get("/api/csrf").status_code == 401


def test_validate_clean_csv(client):
    login(client, "analyst", "analyst12345")
    response = upload(client, "operations_clean.csv")
    assert response.status_code == 201
    data = response.get_json()
    assert data["ok"] is True
    assert data["status"] == "validated"
    assert data["summary"]["total_rows"] == 12
    assert data["summary"]["valid_rows"] == 12
    assert data["summary"]["warning_rows"] == 0
    assert data["summary"]["error_rows"] == 0
    assert data["summary"]["duplicate_rows"] == 0
    assert data["issues"] == []
    assert data["duplicates"] == []
    assert len(data["preview"]) == 12
    preview_by_row = {row["row_number"]: row for row in data["preview"]}
    assert preview_by_row[2]["operation_date"] == "2026-06-01"
    assert (
        preview_by_row[6]["operation_date"] == "2026-06-11"
    )  # ISO-дата не переворачивается


def test_validate_problems_csv_finds_errors_duplicates_and_warnings(client, app):
    login(client, "admin", "admin12345")
    clean = upload(client, "operations_clean.csv").get_json()
    assert (
        client.post(
            "/api/import/commit", json={"session_id": clean["session_id"]}
        ).status_code
        == 200
    )

    login(client, "analyst", "analyst12345")
    response = upload(client, "operations_problems.csv")
    assert response.status_code == 201
    data = response.get_json()
    summary = data["summary"]
    assert summary["total_rows"] == 22
    assert summary["valid_rows"] == 6
    assert summary["warning_rows"] == 6
    assert summary["error_rows"] == 7
    assert summary["duplicate_rows"] == 3

    codes = {issue["code"]: issue["count"] for issue in data["issues"]}
    assert codes["date_missing"] == 1
    assert codes["date_invalid"] == 2
    assert codes["date_future"] == 1
    assert codes["client_missing"] == 2
    assert codes["amount_missing"] == 1
    assert codes["amount_invalid"] == 1
    assert codes["amount_non_positive"] == 2
    assert codes["amount_anomaly"] == 1
    assert codes["payment_status_missing"] == 1
    assert codes["payment_unconfirmed"] == 1
    assert codes["phone_invalid"] == 1
    assert codes["email_invalid"] == 1
    assert codes["duplicate_in_file"] == 2
    assert codes["duplicate_in_db"] == 1

    reasons = sorted(d["reason"] for d in data["duplicates"])
    assert reasons == ["database", "file", "file"]
    db_duplicate = next(d for d in data["duplicates"] if d["reason"] == "database")
    assert db_duplicate["existing_record_id"] is not None

    preview_by_row = {row["row_number"]: row for row in data["preview"]}
    assert preview_by_row[3]["status"] == "duplicate"
    assert preview_by_row[4]["issues"][0]["code"] == "date_missing"
    assert preview_by_row[6]["issues"][0]["severity"] == "warning"
    assert len(preview_by_row[20]["issues"]) == 3


def test_commit_permissions_and_idempotency(client, app):
    login(client, "analyst", "analyst12345")
    session_id = upload(client, "operations_clean.csv").get_json()["session_id"]

    forbidden = client.post("/api/import/commit", json={"session_id": session_id})
    assert forbidden.status_code == 403
    assert "только администратору" in forbidden.get_json()["error"]

    login(client, "admin", "admin12345")
    ok = client.post("/api/import/commit", json={"session_id": session_id})
    assert ok.status_code == 200
    assert ok.get_json()["imported_rows"] == 12
    assert ok.get_json()["skipped_rows"] == 0
    assert ok.get_json()["status"] == "committed"

    repeated = client.post("/api/import/commit", json={"session_id": session_id})
    assert repeated.status_code == 409
    assert "уже подтверждён" in repeated.get_json()["error"]

    assert (
        client.post("/api/import/commit", json={"session_id": 999}).status_code == 404
    )
    assert (
        client.post("/api/import/commit", json={"session_id": "abc"}).status_code == 400
    )
    assert client.post("/api/import/commit", json={}).status_code == 400

    with app.app_context():
        session = db.session.get(ImportSession, session_id)
        assert session.status == "committed"
        assert session.imported_rows == 12
        assert session.committed_at is not None


def test_validate_rejects_bad_files(client):
    login(client, "analyst", "analyst12345")

    not_csv = client.post(
        "/api/import/validate",
        data={"file": (io.BytesIO(b"hello"), "notes.txt")},
        content_type="multipart/form-data",
    )
    assert not_csv.status_code == 400

    missing_file = client.post(
        "/api/import/validate", data={}, content_type="multipart/form-data"
    )
    assert missing_file.status_code == 400

    bad_columns = client.post(
        "/api/import/validate",
        data={
            "file": (
                io.BytesIO("Дата,Клиент\n2026-01-01,Иван\n".encode("utf-8")),
                "bad.csv",
            )
        },
        content_type="multipart/form-data",
    )
    assert bad_columns.status_code == 422
    assert "обязательных колонок" in bad_columns.get_json()["error"]
    assert bad_columns.get_json()["status"] == "failed"

    empty = client.post(
        "/api/import/validate",
        data={"file": (io.BytesIO("Дата,Клиент,Сумма\n".encode("utf-8")), "empty.csv")},
        content_type="multipart/form-data",
    )
    assert empty.status_code == 422


def test_report_and_imports_endpoints(client):
    login(client, "admin", "admin12345")
    clean = upload(client, "operations_clean.csv").get_json()
    client.post("/api/import/commit", json={"session_id": clean["session_id"]})
    problems = upload(client, "operations_problems.csv").get_json()

    listing = client.get("/api/imports").get_json()
    assert listing["ok"] is True
    assert [item["id"] for item in listing["items"]] == [
        problems["session_id"],
        clean["session_id"],
    ]

    report = client.get(f"/api/imports/{problems['session_id']}/report")
    assert report.status_code == 200
    payload = report.get_json()
    assert payload["session"]["total_rows"] == 22
    assert payload["issues_total"] == sum(i["count"] for i in payload["issues"])
    assert len(payload["duplicates"]) == 3
    assert len(payload["rows"]) == 22

    assert client.get("/api/imports/9999/report").status_code == 404


def test_records_endpoint(client):
    login(client, "admin", "admin12345")
    clean = upload(client, "operations_clean.csv").get_json()
    client.post("/api/import/commit", json={"session_id": clean["session_id"]})

    data = client.get("/api/records").get_json()
    assert data["total"] == 12
    assert len(data["items"]) == 12
    assert data["items"][0]["client_name"] == "Ольга Петрова"

    limited = client.get("/api/records?limit=3").get_json()
    assert len(limited["items"]) == 3
    assert limited["total"] == 12


def test_admin_users_api(client, app):
    login(client, "analyst", "analyst12345")
    assert client.get("/api/admin/users").status_code == 403
    assert (
        client.post("/api/admin/users/2/role", json={"role": "admin"}).status_code
        == 403
    )

    login(client, "admin", "admin12345")
    users = client.get("/api/admin/users").get_json()
    assert [u["username"] for u in users["items"]] == ["admin", "analyst"]

    changed = client.post("/api/admin/users/2/role", json={"role": "admin"})
    assert changed.status_code == 200
    assert changed.get_json()["role"] == "admin"

    assert (
        client.post("/api/admin/users/2/role", json={"role": "superuser"}).status_code
        == 400
    )
    assert (
        client.post("/api/admin/users/1/role", json={"role": "analyst"}).status_code
        == 400
    )
    assert (
        client.post("/api/admin/users/999/role", json={"role": "admin"}).status_code
        == 404
    )

    with app.app_context():
        assert db.session.get(User, 2).role == "admin"


def test_api_unknown_route_returns_json_404(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.is_json
    assert response.get_json()["ok"] is False
