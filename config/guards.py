"""Проверка настроек перед запуском на сервере."""

from django.core.exceptions import ImproperlyConfigured

# Значения из образцов. Они лежат в git, значит известны всем.
SAMPLE_SECRET_KEYS = {"change-me", "build-only"}
SAMPLE_DB_PASSWORDS = {"", "repetitor", "ПАРОЛЬ"}
MIN_SECRET_KEY_LENGTH = 50


def require_safe_settings(*, secret_key, allowed_hosts, db_password):
    """Не дать сайту подняться с настройками из образца.

    С известным SECRET_KEY подделывается кука сессии, то есть вход под кем
    угодно. Такую ошибку лучше увидеть при запуске, чем после взлома, поэтому
    здесь исключение, а не предупреждение в логе. Все проблемы перечисляем
    сразу, чтобы не чинить их по одной перезапусками.
    """
    problems = []
    if secret_key in SAMPLE_SECRET_KEYS or len(secret_key) < MIN_SECRET_KEY_LENGTH:
        problems.append(
            f"SECRET_KEY: нужен случайный, не короче {MIN_SECRET_KEY_LENGTH} символов"
        )
    if not allowed_hosts or "*" in allowed_hosts:
        problems.append("ALLOWED_HOSTS: нужен домен сайта, пусто и * не годятся")
    if db_password in SAMPLE_DB_PASSWORDS:
        problems.append("DATABASE_URL: пароль базы пустой или из образца")
    if problems:
        raise ImproperlyConfigured(
            "Небезопасные настройки в .env, сайт не запущен. " + "; ".join(problems)
        )
