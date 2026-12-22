# Сборка стилей. Отдельный этап: сама программа Tailwind (43 МБ) в готовый
# образ не попадает, из неё нужен только tailwind.css.
FROM python:3.12-slim AS css
WORKDIR /build
COPY frontend/ frontend/
RUN python frontend/get_tailwind.py /usr/local/bin/tailwindcss
COPY templates/ templates/
COPY core/forms.py core/forms.py
COPY core/static/ core/static/
RUN tailwindcss -c frontend/tailwind.config.js -i frontend/tailwind.css \
    -o tailwind.css --minify

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# cron нужен третьему контейнеру: он гоняет очередь уведомлений и ночную
# достройку расписания. Образ у web, bot и cron общий, различаются команды.
# gettext собирает переводы из locale/ (compilemessages ниже).
RUN apt-get update \
    && apt-get install -y --no-install-recommends cron gettext \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
COPY --from=css /build/tailwind.css core/static/core/tailwind.css

# Переводы: из django.po собираем django.mo, который читает Django. В git
# лежит только .po, поэтому собранный файл не может от него отстать.
RUN DJANGO_BUILD=1 SECRET_KEY=build-only DATABASE_URL=postgres://none@none/none \
    python manage.py compilemessages

# Собираем статику в образ. Отдаёт её whitenoise, а берёт из STATIC_ROOT, и
# без этого шага страницы админки упадут: в staticfiles.json лежат отпечатки
# имён, на которые ссылается {% static %}.
#
# Ключи здесь фальшивые и нужны только чтобы настройки прочитались: до базы
# collectstatic не доходит, а настоящие секреты в образ попадать не должны.
RUN DJANGO_BUILD=1 SECRET_KEY=build-only DATABASE_URL=postgres://none@none/none \
    python manage.py collectstatic --noinput
