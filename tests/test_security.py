"""Тесты безопасности: CSRF-защита, хранение паролей, ограничение размера файла."""

import io
import re

import pytest

from import_quality import create_app, db
from import_quality.models import User


@pytest.fixture()
def csrf_app(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'csrf.db'}",
            "SECRET_KEY": "csrf-test-secret",
        }
    )
    with app.app_context():
        db.create_all()
        admin = User(username="admin", email="admin@test.local", role="admin")
        admin.set_password("admin12345")
        db.session.add(admin)
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)
    assert match, "CSRF-токен не найден в форме"
    return match.group(1)


def test_login_form_requires_csrf_token(csrf_app):
    client = csrf_app.test_client()
    page = client.get("/login").get_data(as_text=True)
    token = _csrf_from(page)

    without_token = client.post(
        "/login", data={"username": "admin", "password": "admin12345"}
    )
    assert without_token.status_code == 400
    assert "CSRF" in without_token.get_data(as_text=True)

    with_token = client.post(
        "/login",
        data={"username": "admin", "password": "admin12345", "csrf_token": token},
        follow_redirects=True,
    )
    assert with_token.status_code == 200
    assert "Вы вошли как admin" in with_token.get_data(as_text=True)


def test_api_post_requires_csrf_header(csrf_app):
    client = csrf_app.test_client()
    token = _csrf_from(client.get("/login").get_data(as_text=True))
    client.post(
        "/login",
        data={"username": "admin", "password": "admin12345", "csrf_token": token},
    )

    csv_bytes = b"Date,Client,Amount\n"
    # без заголовка X-CSRFToken API отвечает 400
    response = client.post(
        "/api/import/commit",
        json={"session_id": 1},
    )
    assert response.status_code == 400
    assert response.is_json
    assert "CSRF" in response.get_json()["error"]

    # токен для API выдаётся только аутентифицированному пользователю
    api_token = client.get("/api/csrf").get_json()["csrf_token"]
    assert api_token
    with_header = client.post(
        "/api/import/commit",
        json={"session_id": 999},
        headers={"X-CSRFToken": api_token},
    )
    assert with_header.status_code == 404  # CSRF пройден, сессия не найдена


def test_passwords_are_hashed_and_not_stored_in_plain_text(csrf_app):
    with csrf_app.app_context():
        user = User.query.filter_by(username="admin").first()
        assert user.password_hash != "admin12345"
        assert user.password_hash.startswith(("scrypt:", "pbkdf2:"))
        assert user.check_password("admin12345")
        assert not user.check_password("admin1234")


def test_oversized_upload_is_rejected(client):
    from conftest import login

    login(client, "admin", "admin12345")
    big = io.BytesIO(b"x" * (5 * 1024 * 1024 + 100))
    response = client.post(
        "/imports/upload",
        data={"file": (big, "big.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 413
    assert "5 МБ" in response.get_data(as_text=True)
