"""Формы WTForms: вход и регистрация."""

from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import (
    DataRequired,
    Email,
    EqualTo,
    Length,
    Regexp,
    ValidationError,
)

from .models import User


class LoginForm(FlaskForm):
    username = StringField(
        "Логин", validators=[DataRequired(message="Укажите логин"), Length(max=64)]
    )
    password = PasswordField(
        "Пароль", validators=[DataRequired(message="Укажите пароль")]
    )
    remember = BooleanField("Запомнить меня")
    submit = SubmitField("Войти")


class RegisterForm(FlaskForm):
    username = StringField(
        "Логин",
        validators=[
            DataRequired(message="Укажите логин"),
            Length(min=3, max=64, message="Логин должен содержать от 3 до 64 символов"),
            Regexp(
                r"^[A-Za-z0-9_.-]+$",
                message="Допустимы латинские буквы, цифры, знаки _ . -",
            ),
        ],
    )
    email = StringField(
        "Email",
        validators=[
            DataRequired(message="Укажите email"),
            Email(message="Некорректный адрес электронной почты"),
            Length(max=120),
        ],
    )
    password = PasswordField(
        "Пароль",
        validators=[
            DataRequired(message="Укажите пароль"),
            Length(min=8, max=128, message="Пароль должен быть не короче 8 символов"),
        ],
    )
    password2 = PasswordField(
        "Повтор пароля",
        validators=[
            DataRequired(message="Повторите пароль"),
            EqualTo("password", message="Пароли не совпадают"),
        ],
    )
    submit = SubmitField("Зарегистрироваться")

    def validate_username(self, field):
        if User.query.filter_by(username=field.data.strip()).first():
            raise ValidationError("Такой логин уже занят")

    def validate_email(self, field):
        if User.query.filter_by(email=field.data.strip().lower()).first():
            raise ValidationError("Этот email уже зарегистрирован")
