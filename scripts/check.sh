#!/usr/bin/env bash
# Поднимает окружение, применяет миграции, гоняет тесты и дёргает главную.
# Любая неудача — ненулевой код возврата.
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
    echo "==> .env не найден, копирую из .env.example"
    cp .env.example .env
fi

# shellcheck disable=SC1091
set -a; . ./.env; set +a
PORT="${WEB_PORT:-8000}"

if [ "${DEBUG:-0}" != "1" ]; then
    echo "!! Это проверка для разработки, а в .env стоит DEBUG=0."
    echo "   На сервере обновление и проверка — ./scripts/deploy.sh"
    exit 1
fi

fail() {
    echo "!! ПРОВАЛ: $1"
    docker compose ps
    docker compose logs --tail=50
    exit 1
}

echo "==> Сборка и запуск контейнеров"
docker compose up -d --build || fail "контейнеры не поднялись"

echo "==> Жду db"
for i in $(seq 1 60); do
    if [ "$(docker compose ps -q db | xargs -r docker inspect -f '{{.State.Health.Status}}')" = "healthy" ]; then
        break
    fi
    [ "$i" = "60" ] && fail "db не стала healthy"
    sleep 1
done

echo "==> Миграции"
docker compose exec -T web python manage.py migrate --noinput || fail "миграции"

echo "==> Настройки сервера (check --deploy)"
# Секреты здесь одноразовые: проверяем не их, а настройки при DEBUG=0.
docker compose exec -T -e DEBUG=0 -e ALLOWED_HOSTS=example.org \
    -e SECRET_KEY="$(head -c 48 /dev/urandom | base64 -w0)" \
    -e DATABASE_URL=postgres://check:only-for-this-check@db/none \
    web python manage.py check --deploy --fail-level WARNING \
    || fail "настройки для сервера с предупреждениями"

echo "==> Тесты"
docker compose exec -T web python manage.py test --noinput || fail "тесты"

echo "==> Жду web на :$PORT"
for i in $(seq 1 30); do
    if curl -fsSL "http://localhost:$PORT/" -o /dev/null 2>/dev/null; then
        break
    fi
    [ "$i" = "30" ] && fail "web не отвечает на http://localhost:$PORT/"
    sleep 1
done

# Корень уводит на язык по браузеру, поэтому проверяем оба префикса явно.
for lang in ru es; do
    echo "==> curl /$lang/"
    code="$(curl -fsS -o /dev/null -w '%{http_code}' "http://localhost:$PORT/$lang/")" \
        || fail "лендинг /$lang/ не отдался"
    [ "$code" = "200" ] || fail "лендинг /$lang/ ответил $code вместо 200"
done

echo "==> curl / (редирект на язык)"
curl -fsSL "http://localhost:$PORT/" -o /dev/null || fail "с / не получилось попасть на лендинг"

echo "==> Проверяю разделы лендинга"
# Отзывов в списке нет намеренно: без опубликованных отзывов раздел скрыт.
body="$(curl -fsS "http://localhost:$PORT/ru/")" || fail "curl вернул ошибку"
for anchor in about directions price faq lead; do
    case "$body" in
        *"id=\"$anchor\""*) ;;
        *) fail "на лендинге нет секции #$anchor" ;;
    esac
done

echo "==> curl /ru/privacy/"
curl -fsS "http://localhost:$PORT/ru/privacy/" -o /dev/null || fail "политика не открылась"

echo "==> curl /ru/login/"
curl -fsS "http://localhost:$PORT/ru/login/" -o /dev/null || fail "страница входа не открылась"

echo "==> Кабинет закрыт для неавторизованных"
for page in cabinet cabinet/schedule cabinet/schedule/past cabinet/homework cabinet/feedback cabinet/review cabinet/profile cabinet/file/1 cabinet/lesson/1/reschedule \
    cabinet/tutor cabinet/tutor/students cabinet/tutor/students/1 cabinet/tutor/calendar cabinet/tutor/chats cabinet/tutor/chats/1 \
    cabinet/tutor/lesson/new cabinet/tutor/lesson/1 cabinet/tutor/lesson/1/move cabinet/tutor/lesson/1/cancel \
    cabinet/tutor/homework cabinet/tutor/homework/1 cabinet/tutor/homework/new/1 \
    cabinet/tutor/availability cabinet/tutor/availability/window/new cabinet/tutor/availability/window/1 \
    cabinet/tutor/availability/exception/new cabinet/tutor/availability/exception/1; do
    url="http://localhost:$PORT/ru/$page/"
    code="$(curl -s -o /dev/null -w '%{http_code}' "$url")"
    [ "$code" = "302" ] || fail "/ru/$page/ ответил $code вместо редиректа на вход"
    location="$(curl -s -o /dev/null -w '%{redirect_url}' "$url")"
    case "$location" in
        *"/login/"*) ;;
        *) fail "/ru/$page/ увёл на $location вместо страницы входа" ;;
    esac
done

echo "==> Проверяю, что bot жив"
[ "$(docker compose ps -q bot | xargs -r docker inspect -f '{{.State.Running}}')" = "true" ] || fail "bot не запущен"

echo "==> Проверяю, что cron жив и знает про задачи"
[ "$(docker compose ps -q cron | xargs -r docker inspect -f '{{.State.Running}}')" = "true" ] || fail "cron не запущен"
docker compose exec -T cron crontab -l | grep -q "send_notifications" \
    || fail "в расписании нет разбора очереди уведомлений"

echo "==> Очередь уведомлений разбирается"
docker compose exec -T cron python manage.py send_notifications >/dev/null \
    || fail "send_notifications упала"

echo "==> ВСЁ ЗЕЛЁНОЕ"
