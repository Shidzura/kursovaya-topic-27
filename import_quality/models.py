"""Модели базы данных: пользователи, сессии импорта, строки, ошибки, дубликаты, записи."""

from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from . import db

ROLE_ADMIN = "admin"
ROLE_ANALYST = "analyst"
ROLE_TITLES = {ROLE_ADMIN: "Администратор", ROLE_ANALYST: "Аналитик"}
ROLES = tuple(ROLE_TITLES)

SESSION_DRAFT = "draft"
SESSION_VALIDATED = "validated"
SESSION_COMMITTED = "committed"
SESSION_FAILED = "failed"
SESSION_STATUS_TITLES = {
    SESSION_DRAFT: "Черновик",
    SESSION_VALIDATED: "Проверено",
    SESSION_COMMITTED: "Импортировано",
    SESSION_FAILED: "Ошибка файла",
}

ROW_VALID = "valid"
ROW_WARNING = "warning"
ROW_ERROR = "error"
ROW_DUPLICATE = "duplicate"
ROW_IMPORTED = "imported"
ROW_SKIPPED = "skipped"
ROW_STATUS_TITLES = {
    ROW_VALID: "Корректно",
    ROW_WARNING: "С предупреждениями",
    ROW_ERROR: "Ошибка",
    ROW_DUPLICATE: "Дубликат",
    ROW_IMPORTED: "Импортировано",
    ROW_SKIPPED: "Пропущено",
}

SEVERITY_TITLES = {
    "error": "Ошибка",
    "warning": "Предупреждение",
    "duplicate": "Дубликат",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    """Учётная запись пользователя. Роли: администратор и аналитик."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(16), nullable=False, default=ROLE_ANALYST)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    sessions = db.relationship("ImportSession", back_populates="author", lazy="dynamic")

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def role_title(self) -> str:
        return ROLE_TITLES.get(self.role, self.role)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<User {self.username} ({self.role})>"


class ImportSession(db.Model):
    """Сессия импорта: один загруженный CSV-файл и итоги его проверки."""

    __tablename__ = "import_sessions"

    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    checksum = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default=SESSION_DRAFT, index=True)
    error_message = db.Column(db.Text, nullable=True)

    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    validated_at = db.Column(db.DateTime(timezone=True), nullable=True)
    committed_at = db.Column(db.DateTime(timezone=True), nullable=True)

    total_rows = db.Column(db.Integer, nullable=False, default=0)
    valid_rows = db.Column(db.Integer, nullable=False, default=0)
    warning_rows = db.Column(db.Integer, nullable=False, default=0)
    error_rows = db.Column(db.Integer, nullable=False, default=0)
    duplicate_rows = db.Column(db.Integer, nullable=False, default=0)
    imported_rows = db.Column(db.Integer, nullable=False, default=0)

    author = db.relationship("User", back_populates="sessions")
    rows = db.relationship(
        "ImportRow",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ImportRow.row_number",
    )
    duplicates = db.relationship(
        "DuplicateGroup",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="DuplicateGroup.id",
    )
    records = db.relationship("DataRecord", back_populates="session", lazy="dynamic")

    @property
    def status_title(self) -> str:
        return SESSION_STATUS_TITLES.get(self.status, self.status)

    @property
    def importable_rows(self) -> int:
        return self.valid_rows + self.warning_rows

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ImportSession {self.id} {self.filename} {self.status}>"


class ImportRow(db.Model):
    """Строка загруженного файла с нормализованными значениями и статусом."""

    __tablename__ = "import_rows"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("import_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_number = db.Column(db.Integer, nullable=False)
    raw_data = db.Column(db.Text, nullable=False, default="{}")

    client_name = db.Column(db.String(200), nullable=False, default="")
    phone = db.Column(db.String(50), nullable=False, default="")
    email = db.Column(db.String(120), nullable=False, default="")
    operation_date = db.Column(db.Date, nullable=True)
    amount = db.Column(db.Numeric(12, 2), nullable=True)
    payment_status = db.Column(db.String(50), nullable=False, default="")
    category = db.Column(db.String(100), nullable=False, default="")
    manager = db.Column(db.String(100), nullable=False, default="")
    comment = db.Column(db.Text, nullable=False, default="")

    row_hash = db.Column(db.String(64), nullable=False, default="", index=True)
    status = db.Column(db.String(16), nullable=False, default=ROW_VALID, index=True)

    session = db.relationship("ImportSession", back_populates="rows")
    issues = db.relationship(
        "ValidationIssue",
        back_populates="row",
        cascade="all, delete-orphan",
        order_by="ValidationIssue.id",
    )
    duplicate_group = db.relationship(
        "DuplicateGroup",
        back_populates="row",
        uselist=False,
        cascade="all, delete-orphan",
    )

    @property
    def status_title(self) -> str:
        return ROW_STATUS_TITLES.get(self.status, self.status)

    @property
    def issues_text(self) -> str:
        return "; ".join(issue.message for issue in self.issues)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ImportRow {self.row_number} {self.status}>"


class ValidationIssue(db.Model):
    """Замечание к строке: ошибка, предупреждение или дубликат."""

    __tablename__ = "validation_issues"

    id = db.Column(db.Integer, primary_key=True)
    row_id = db.Column(
        db.Integer,
        db.ForeignKey("import_rows.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    field = db.Column(db.String(50), nullable=False, default="")
    code = db.Column(db.String(50), nullable=False, index=True)
    message = db.Column(db.String(255), nullable=False)
    severity = db.Column(db.String(16), nullable=False)  # error | warning | duplicate

    row = db.relationship("ImportRow", back_populates="issues")

    @property
    def severity_title(self) -> str:
        return SEVERITY_TITLES.get(self.severity, self.severity)


class DuplicateGroup(db.Model):
    """Найденный дубликат: внутри файла (reason=file) или в базе (reason=database)."""

    __tablename__ = "duplicate_groups"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("import_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_id = db.Column(
        db.Integer,
        db.ForeignKey("import_rows.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    row_hash = db.Column(db.String(64), nullable=False)
    reason = db.Column(db.String(16), nullable=False, default="file")  # file | database
    existing_row_number = db.Column(db.Integer, nullable=True)
    existing_record_id = db.Column(
        db.Integer, db.ForeignKey("data_records.id"), nullable=True
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    session = db.relationship("ImportSession", back_populates="duplicates")
    row = db.relationship("ImportRow", back_populates="duplicate_group")
    existing_record = db.relationship("DataRecord", back_populates="duplicate_links")

    @property
    def reason_title(self) -> str:
        return "Дубликат в файле" if self.reason == "file" else "Дубликат в базе данных"


class DataRecord(db.Model):
    """Запись реестра, успешно импортированная из CSV в базу данных."""

    __tablename__ = "data_records"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer, db.ForeignKey("import_sessions.id"), nullable=False, index=True
    )
    row_number = db.Column(db.Integer, nullable=False)

    client_name = db.Column(db.String(200), nullable=False)
    phone = db.Column(db.String(50), nullable=False, default="")
    email = db.Column(db.String(120), nullable=False, default="")
    operation_date = db.Column(db.Date, nullable=True)
    amount = db.Column(db.Numeric(12, 2), nullable=True)
    payment_status = db.Column(db.String(50), nullable=False, default="")
    category = db.Column(db.String(100), nullable=False, default="")
    manager = db.Column(db.String(100), nullable=False, default="")
    comment = db.Column(db.Text, nullable=False, default="")

    row_hash = db.Column(db.String(64), nullable=False, unique=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    session = db.relationship("ImportSession", back_populates="records")
    duplicate_links = db.relationship(
        "DuplicateGroup", back_populates="existing_record", lazy="dynamic"
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<DataRecord {self.id} {self.client_name}>"
