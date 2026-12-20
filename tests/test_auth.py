"""Тесты регистрации, входа, выхода и ограничения доступа к страницам."""

from conftest import login, logout

from import_quality.models import ROLE_ANALYST, User


def test_register_creates_analyst_and_logs_in(client, app):
    response = client.post(
        "/register",
        data={
            "username": "newuser",
            "email": "newuser@example.kg",
            "password": "password123",
            "password2": "password123",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Регистрация завершена" in response.get_data(as_text=True)

    with app.app_context():
        user = User.query.filter_by(username="newuser").first()
        assert user is not None
        assert user.role == ROLE_ANALYST
        assert user.password_hash != "password123"
        assert user.check_password("password123")


def test_register_rejects_duplicate_login_and_password_mismatch(client, app):
    response = client.post(
        "/register",
        data={
            "username": "admin",
            "email": "other@example.kg",
            "password": "password123",
            "password2": "different123",
        },
    )
    text = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Такой логин уже занят" in text
    assert "Пароли не совпадают" in text
    with app.app_context():
        assert User.query.filter_by(email="other@example.kg").first() is None


def test_login_logout_and_wrong_password(client):
    response = login(client, "admin", "wrong-password")
    assert "Неверный логин или пароль" in response.get_data(as_text=True)

    response = login(client, "admin", "admin12345")
    text = response.get_data(as_text=True)
    assert "Вы вошли как admin (Администратор)" in text

    response = logout(client)
    assert "Вы вышли из аккаунта" in response.get_data(as_text=True)
    assert "Войти в систему" in response.get_data(as_text=True)


def test_login_does_not_redirect_to_external_site(client):
    response = client.post(
        "/login?next=https://evil.example/phish",
        data={"username": "admin", "password": "admin12345"},
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/"


def test_pages_require_login(client):
    for path in ("/imports", "/imports/1", "/records", "/admin/users"):
        response = client.get(path)
        assert response.status_code == 302, path
        assert "/login" in response.headers["Location"]
