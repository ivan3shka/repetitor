#!/usr/bin/env bash
# Первый запуск и каждое обновление на сервере:
# сборка → копия базы → миграции → запуск → проверка.
# Любая неудача до запуска оставляет работать прежнюю версию.
set -euo pipefail
cd "$(dirname "$0")/.."

fail() { echo "!! СТОП: $1" >&2; exit 1; }
setting() { grep -m1 "^$1=" .env | cut -d= -f2- || true; }

[ -f .env ] || fail "нет .env, скопируйте его из .env.production.example"
[ "$(setting DEBUG)" = "0" ] || fail "в .env стоит не DEBUG=0"
case "$(setting COMPOSE_FILE)" in
    *docker-compose.prod.yml*) ;;
    *) fail "в .env нет строки COMPOSE_FILE из .env.production.example" ;;
esac
DOMAIN="$(setting DOMAIN)"

# Создаём папки сами: созданные докером принадлежали бы root.
mkdir -p media/site media/gallery backups letsencrypt/conf letsencrypt/www

echo "==> Сборка"
docker compose build

echo "==> База"
docker compose up -d --wait db

echo "==> Проверка настроек"
docker compose run --rm --no-deps web python manage.py check --deploy --fail-level WARNING

echo "==> Копия базы перед миграциями"
docker compose run --rm backup before-deploy

echo "==> Миграции"
docker compose run --rm web python manage.py migrate --noinput

echo "==> Запуск"
docker compose up -d --remove-orphans

echo "==> Жду сайт"
# Сертификат здесь не проверяем (-k): его может ещё не быть, это проверка сайта.
if [ -n "$(docker compose exec -T nginx sh -c 'ls /etc/nginx/conf.d/https.conf 2>/dev/null' || true)" ]; then
    url="https://$DOMAIN/ru/login/"; resolve="$DOMAIN:443:127.0.0.1"
else
    url=""
fi
for i in $(seq 1 30); do
    if [ -n "$url" ]; then
        curl -kfsS --resolve "$resolve" "$url" -o /dev/null 2>/dev/null && break
    else
        # Мимо nginx, поэтому заголовок о https ставим сами.
        curl -fsS -H "Host: $DOMAIN" -H "X-Forwarded-Proto: https" -o /dev/null \
            "http://127.0.0.1:$(setting WEB_PORT)/ru/login/" 2>/dev/null && break
    fi
    [ "$i" = 30 ] && { docker compose logs --tail=40 web nginx; fail "сайт не отвечает"; }
    sleep 1
done

for service in bot cron backup nginx; do
    [ -n "$(docker compose ps -q --status running "$service")" ] || fail "не работает $service"
done

if [ -n "$url" ]; then
    echo "==> ГОТОВО: https://$DOMAIN/"
else
    echo "==> Сайт работает, но сертификата ещё нет. Дальше: ./scripts/https.sh"
fi
