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

echo "==> Тесты"
docker compose exec -T web python manage.py test --noinput || fail "тесты"

echo "==> Жду web на :$PORT"
for i in $(seq 1 30); do
    if curl -fsS "http://localhost:$PORT/" -o /dev/null 2>/dev/null; then
        break
    fi
    [ "$i" = "30" ] && fail "web не отвечает на http://localhost:$PORT/"
    sleep 1
done

echo "==> curl /"
body="$(curl -fsS "http://localhost:$PORT/")" || fail "curl вернул ошибку"
echo "$body"
case "$body" in
    *работает*) ;;
    *) fail "на / нет текста «работает»" ;;
esac

echo "==> Проверяю, что bot жив"
[ "$(docker compose ps -q bot | xargs -r docker inspect -f '{{.State.Running}}')" = "true" ] || fail "bot не запущен"

echo "==> ВСЁ ЗЕЛЁНОЕ"
