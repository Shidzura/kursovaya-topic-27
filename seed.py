"""Наполнение базы демонстрационными данными.

Запуск:
    .venv/bin/python seed.py

Скрипт создаёт пользователей admin/analyst, проверяет и импортирует
operations_clean.csv, затем загружает operations_problems.csv (без подтверждения),
чтобы на дашборде сразу были данные для отчётов и графиков.
"""

from datetime import date
from pathlib import Path

from import_quality import create_app, db
from import_quality.models import (
    ROLE_ADMIN,
    ROLE_ANALYST,
    SESSION_COMMITTED,
    ImportSession,
    User,
)
from import_quality.services.validator import commit_session, validate_upload

BASE_DIR = Path(__file__).resolve().parent
SAMPLE_DIR = BASE_DIR / "sample_data"


def ensure_user(username: str, email: str, password: str, role: str) -> User:
    user = User.query.filter_by(username=username).first()
    if user is None:
        user = User(username=username, email=email, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        print(f"  + пользователь {username} ({role})")
    return user


def main() -> None:
    app = create_app()
    with app.app_context():
        db.create_all()

        print("Пользователи:")
        admin = ensure_user("admin", "admin@example.kg", "admin12345", ROLE_ADMIN)
        analyst = ensure_user(
            "analyst", "analyst@example.kg", "analyst12345", ROLE_ANALYST
        )

        if ImportSession.query.count() > 0:
            print("Сессии импорта уже есть — демо-данные не добавляются.")
            return

        today = date(2026, 12, 20)
        print("Демо-импорты:")

        clean_bytes = (SAMPLE_DIR / "operations_clean.csv").read_bytes()
        clean = validate_upload("operations_clean.csv", clean_bytes, admin, today=today)
        result = commit_session(clean)
        print(
            f"  + operations_clean.csv: строк {clean.total_rows}, "
            f"импортировано {result['imported_rows']} (сессия №{clean.id})"
        )

        problems_bytes = (SAMPLE_DIR / "operations_problems.csv").read_bytes()
        problems = validate_upload(
            "operations_problems.csv", problems_bytes, analyst, today=today
        )
        print(
            f"  + operations_problems.csv: строк {problems.total_rows}, "
            f"корректных {problems.valid_rows}, с предупреждениями {problems.warning_rows}, "
            f"ошибок {problems.error_rows}, дубликатов {problems.duplicate_rows} (сессия №{problems.id})"
        )

        committed = ImportSession.query.filter_by(status=SESSION_COMMITTED).count()
        print(
            f"Готово: сессий импорта — {ImportSession.query.count()}, подтверждённых — {committed}."
        )
        print("Демо-доступ: admin / admin12345, analyst / analyst12345")


if __name__ == "__main__":
    main()
