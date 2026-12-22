#!/usr/bin/env bash
# Первый сертификат Let's Encrypt. Нужен один раз, продлевается он сам.
# Запускать после scripts/deploy.sh. Certbot спросит почту и согласие с правилами.
set -euo pipefail
cd "$(dirname "$0")/.."

DOMAIN="$(grep -m1 '^DOMAIN=' .env | cut -d= -f2-)"
[ -n "$DOMAIN" ] || { echo "!! В .env не заполнен DOMAIN" >&2; exit 1; }

docker compose run --rm --entrypoint certbot certbot certonly \
    --webroot --webroot-path /var/www/certbot \
    --cert-name site --domain "$DOMAIN" "$@"

# Перезапуск, а не reload: при старте nginx решает, включать ли https.
docker compose restart nginx
echo "==> Сертификат получен: https://$DOMAIN/"
