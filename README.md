# Сайт репетитора по математике + Telegram-бот

Каркас: Django 5 (`web`, gunicorn), PostgreSQL 16 (`db`), процесс бота (`bot`, пока заглушка).

## Запуск локально

```bash
cp .env.example .env        # при желании поправить SECRET_KEY и пароли
docker compose up -d --build
docker compose exec web python manage.py migrate
open http://localhost:8000/ # должно быть «работает»
./scripts/check.sh          # прогнать всю проверку целиком
```

## Кабинет и вход

```bash
docker compose exec web python manage.py createsuperuser  # заводит репетитора (role=tutor)
open http://localhost:8000/ru/login/                      # вход по email и паролю
```

Учеников заводит репетитор в админке: пароль генерируется сам и показывается
один раз сообщением. При первом входе ученик обязан его сменить.

## Регулярные задачи

Пока команда одна, cron настроим на шаге 7 вместе с уведомлениями:

```bash
# Раз в сутки: чистит историю неудачных входов старше 24 часов.
docker compose exec web python manage.py purge_login_attempts
```
