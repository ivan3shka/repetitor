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
