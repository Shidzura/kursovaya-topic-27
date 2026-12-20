"""Общие фикстуры тестов: приложение с временной БД, клиент, пользователи."""

import io
from pathlib import Path

import pytest

from import_quality import create_app, db
from import_quality.models import ROLE_ADMIN, ROLE_ANALYST, User

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample_data"


@pytest.fixture()
def app(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
            "SECRET_KEY": "test-secret",
        }
    )
    with app.app_context():
        db.create_all()
        admin = User(username="admin", email="admin@test.local", role=ROLE_ADMIN)
        admin.set_password("admin12345")
        analyst = User(
            username="analyst", email="analyst@test.local", role=ROLE_ANALYST
        )
        analyst.set_password("analyst12345")
        db.session.add_all([admin, analyst])
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, username="admin", password="admin12345"):
    # сначала выходим из предыдущей учётной записи, чтобы можно было сменить пользователя
    client.post("/logout")
    return client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=True,
    )


def logout(client):
    return client.post("/logout", follow_redirects=True)


def csv_file(name: str):
    return io.BytesIO((SAMPLE_DIR / name).read_bytes())


def upload(client, name: str, filename: str | None = None):
    """Загружает CSV через JSON API и возвращает объект ответа."""
    return client.post(
        "/api/import/validate",
        data={"file": (csv_file(name), filename or name)},
        content_type="multipart/form-data",
    )


def make_csv(
    rows: list[str],
    header: str = "Дата,Клиент,Телефон,Email,Сумма,Статус,Категория,Менеджер,Комментарий",
) -> io.BytesIO:
    text = "\n".join([header, *rows]) + "\n"
    return io.BytesIO(text.encode("utf-8"))
