FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# cron нужен третьему контейнеру: он гоняет очередь уведомлений и ночную
# достройку расписания. Образ у web, bot и cron общий, различаются команды.
RUN apt-get update \
    && apt-get install -y --no-install-recommends cron \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Собираем статику в образ. Отдаёт её whitenoise, а берёт из STATIC_ROOT, и
# без этого шага страницы админки упадут: в staticfiles.json лежат отпечатки
# имён, на которые ссылается {% static %}.
#
# Ключи здесь фальшивые и нужны только чтобы настройки прочитались: до базы
# collectstatic не доходит, а настоящие секреты в образ попадать не должны.
RUN SECRET_KEY=build-only DATABASE_URL=postgres://none@none/none \
    python manage.py collectstatic --noinput
