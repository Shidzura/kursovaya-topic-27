"""Фабрика Flask-приложения «Система импорта и контроля качества данных»."""

from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFError, CSRFProtect

db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()
csrf = CSRFProtect()


def create_app(config_object=None) -> Flask:
    """Создаёт приложение. config_object — класс конфигурации или словарь."""
    app = Flask(__name__, instance_relative_config=True)

    from config import Config

    app.config.from_object(Config)
    if isinstance(config_object, dict):
        app.config.update(config_object)
    elif config_object is not None:
        app.config.from_object(config_object)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    login_manager.login_view = "auth.login"
    login_manager.login_message = "Войдите, чтобы продолжить работу."
    login_manager.login_message_category = "warning"

    from . import models  # noqa: F401  (регистрирует модели)
    from .api import api_bp
    from .auth import auth_bp
    from .views import main_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(api_bp)

    @login_manager.user_loader
    def load_user(user_id):
        from .models import User

        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    @app.context_processor
    def inject_globals():
        from .models import ROLE_TITLES, ROW_STATUS_TITLES, SESSION_STATUS_TITLES

        return {
            "ROLE_TITLES": ROLE_TITLES,
            "ROW_STATUS_TITLES": ROW_STATUS_TITLES,
            "SESSION_STATUS_TITLES": SESSION_STATUS_TITLES,
            "current_year": datetime.now(timezone.utc).year,
        }

    def _is_api() -> bool:
        return request.path.startswith("/api/")

    @app.errorhandler(CSRFError)
    def handle_csrf(error):
        message = "CSRF-токен отсутствует или недействителен. Обновите страницу и повторите действие."
        if _is_api():
            return jsonify(ok=False, error=message), 400
        return (
            render_template(
                "error.html", code=400, title="Запрос отклонён", message=message
            ),
            400,
        )

    @app.errorhandler(400)
    def handle_400(error):
        if _is_api():
            return jsonify(ok=False, error="Некорректный запрос"), 400
        return (
            render_template(
                "error.html",
                code=400,
                title="Некорректный запрос",
                message="Проверьте данные и повторите попытку.",
            ),
            400,
        )

    @app.errorhandler(403)
    def handle_403(error):
        if _is_api():
            return (
                jsonify(ok=False, error="Недостаточно прав для выполнения действия"),
                403,
            )
        return (
            render_template(
                "error.html",
                code=403,
                title="Доступ запрещён",
                message="У вашей роли нет прав на это действие. Подтверждать импорт может только администратор.",
            ),
            403,
        )

    @app.errorhandler(404)
    def handle_404(error):
        if _is_api():
            return jsonify(ok=False, error="Ресурс не найден"), 404
        return (
            render_template(
                "error.html",
                code=404,
                title="Страница не найдена",
                message="Такой страницы или записи нет.",
            ),
            404,
        )

    @app.errorhandler(413)
    def handle_413(error):
        message = "Файл больше допустимых 5 МБ."
        if _is_api():
            return jsonify(ok=False, error=message), 413
        return (
            render_template(
                "error.html", code=413, title="Файл слишком большой", message=message
            ),
            413,
        )

    @app.errorhandler(405)
    def handle_405(error):
        if _is_api():
            return jsonify(ok=False, error="Метод не поддерживается"), 405
        return (
            render_template(
                "error.html",
                code=405,
                title="Метод не поддерживается",
                message="Действие недоступно этим способом.",
            ),
            405,
        )

    @app.errorhandler(500)
    def handle_500(error):
        db.session.rollback()
        if _is_api():
            return jsonify(ok=False, error="Внутренняя ошибка сервера"), 500
        return (
            render_template(
                "error.html",
                code=500,
                title="Ошибка сервера",
                message="Произошла внутренняя ошибка. Попробуйте ещё раз.",
            ),
            500,
        )

    return app
