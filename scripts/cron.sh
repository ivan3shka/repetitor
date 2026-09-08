#!/usr/bin/env bash
# Запуск планировщика в контейнере.
#
# cron не наследует окружение контейнера: задачам достаётся почти пустой env,
# и manage.py не нашёл бы ни базы, ни SECRET_KEY. Поэтому окружение сначала
# сохраняется в файл, а каждая строка crontab его подключает.
set -euo pipefail

python - <<'PY' > /app/.cron-env
import os
import shlex

# shlex.quote — чтобы пароль с пробелом или кавычкой не разъехался.
for name, value in sorted(os.environ.items()):
    if name.isidentifier():
        print(f"export {name}={shlex.quote(value)}")
PY
chmod 600 /app/.cron-env

crontab /app/deploy/crontab
echo "cron: расписание установлено"
exec cron -f -L 2
