#!/usr/bin/env bash
# Восстановить базу из бэкапа, при желании вместе с файлами учеников.
#
#   ./scripts/restore.sh backups/daily/db-….dump.gpg [backups/weekly/media-….tar.gpg]
#
# Прежняя база не удаляется, а остаётся рядом под другим именем.
set -euo pipefail
cd "$(dirname "$0")/.."

DUMP="${1:-}"; MEDIA="${2:-}"
[ -f "$DUMP" ] || { sed -n '2,6p' "$0"; exit 1; }
[ -z "$MEDIA" ] || [ -f "$MEDIA" ] || { echo "!! Нет файла $MEDIA" >&2; exit 1; }

echo "База сайта будет заменена копией: $DUMP"
[ -z "$MEDIA" ] || echo "Файлы из архива лягут поверх media/: $MEDIA"
read -r -p "Для продолжения напишите «да»: " answer
[ "$answer" = "да" ] || { echo "Отменено."; exit 1; }

docker compose up -d --wait db
docker compose stop web bot cron backup
# Что бы ни случилось дальше, сайт поднимаем обратно.
trap 'docker compose up -d' EXIT

docker compose run --rm -v "$(realpath "$DUMP"):/restore.gpg:ro" backup restore-db /restore.gpg
if [ -n "$MEDIA" ]; then
    docker compose run --rm -v "$(realpath "$MEDIA"):/restore.gpg:ro" \
        -v "$PWD/media:/restored" backup unpack-media /restore.gpg /restored
fi
# Копия могла быть сделана на старой версии сайта.
docker compose run --rm web python manage.py migrate --noinput
echo "==> Восстановлено"
