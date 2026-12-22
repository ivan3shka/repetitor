#!/usr/bin/env bash
# Бэкапы. Работает в контейнере backup, на открытом виде данные не хранит:
# дамп шифруется на лету паролем BACKUP_PASSWORD.
#
#   loop                — ждать 4:00 UTC и делать копию каждый день
#   daily               — копия базы сейчас, раз в неделю ещё и файлов
#   before-deploy       — копия базы перед обновлением, в Telegram не уходит
#   check ФАЙЛ          — пробно восстановить дамп в отдельную базу и удалить её
#   restore-db ФАЙЛ     — восстановить базу, прежняя остаётся под новым именем
#   unpack-media ФАЙЛ К — распаковать архив файлов в папку К
set -euo pipefail
umask 077

ROOT=/backups
STAMP="$(date +%F_%H%M%S)"
export GNUPGHOME=/tmp/gnupg
mkdir -p "$GNUPGHOME" "$ROOT"/{daily,weekly,before-deploy,outbox}

log() { echo "$(date '+%F %T') бэкап: $*"; }

encrypt() {
    gpg --batch --quiet --yes --pinentry-mode loopback --passphrase-fd 3 \
        --cipher-algo AES256 --compress-algo none --symmetric --output "$1" \
        3<<<"$BACKUP_PASSWORD"
}

decrypt() {
    gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 \
        --decrypt "$1" 3<<<"$BACKUP_PASSWORD"
}

# Оставить N самых свежих файлов по маске. Имена наши, с датой, по алфавиту
# они идут по времени.
keep() {
    local count="$1"; shift
    printf '%s\n' "$@" | sort -r | tail -n "+$((count + 1))" | xargs -r rm -f --
}

# Контейнер работает от root. Отдаём копии хозяину папки, чтобы скачать их на
# ноутбук можно было без sudo.
give_to_owner() { chown -R --reference="$ROOT" "$ROOT"; }

# Файл появляется под настоящим именем, только когда он дописан и проверен:
# оборванный дамп не должен выглядеть как годный.
dump_db() {
    local target="$1"
    pg_dump --format=custom | encrypt "$target.part"
    # cat дочитывает остаток: gpg проверяет целостность только в самом конце.
    decrypt "$target.part" | { pg_restore --list >/dev/null && cat >/dev/null; }
    mv "$target.part" "$target"
    log "база сохранена: $target ($(du -h "$target" | cut -f1))"
}

# Поставить на отправку. Telegram принимает от бота файлы до 50 МБ, поэтому
# большой режем на части; склеить обратно: cat имя.part-* > имя
queue() {
    local name; name="$(basename "$1")"
    if [ "$(stat -c %s "$1")" -le $((45 * 1024 * 1024)) ]; then
        ln -f "$1" "$ROOT/outbox/$name"
        return
    fi
    split --bytes=45M "$1" "$ROOT/outbox/.$name.part-"
    local piece
    for piece in "$ROOT/outbox/.$name.part-"*; do
        mv "$piece" "$ROOT/outbox/$(basename "$piece" | cut -c2-)"
    done
}

daily() {
    local db="$ROOT/daily/db-$STAMP.dump.gpg"
    dump_db "$db"
    queue "$db"
    keep 14 "$ROOT"/daily/db-*.gpg

    # Раз в неделю. По возрасту прошлого архива, а не по дню недели: иначе
    # выключенный в воскресенье сервер пропустил бы неделю целиком.
    if [ -z "$(find "$ROOT/weekly" -name 'media-*.gpg' -mmin -$((60 * 24 * 6 + 720)))" ]; then
        # Копия, которую ни разу не восстанавливали, ещё не копия. Не
        # восстановилась — убираем: тогда сработают и повтор, и предупреждение.
        if ! bash "$0" check "$db"; then
            rm -f "$db"
            log "ОШИБКА: дамп не восстановился"
            exit 1
        fi
        ln -f "$db" "$ROOT/weekly/$(basename "$db")"
        local media="$ROOT/weekly/media-$STAMP.tar.gpg"
        # Код 1 у tar — «файл изменился, пока читали»: ученик как раз что-то
        # загружал. Это не повод остаться без архива.
        { tar --create --directory=/media . || [ $? -eq 1 ]; } | encrypt "$media.part"
        decrypt "$media.part" | tar --list >/dev/null
        mv "$media.part" "$media"
        log "файлы сохранены: $media ($(du -h "$media" | cut -f1))"
        queue "$media"
        keep 8 "$ROOT"/weekly/db-*.gpg
        # Архив файлов — это каждый раз все файлы целиком, восемь не нужны.
        keep 2 "$ROOT"/weekly/media-*.gpg
    fi
    # Telegram не привязан — неотправленное не должно забить диск.
    find "$ROOT/outbox" -type f -mtime +14 -delete
    find "$ROOT" -name '*.part' -mmin +1440 -delete
    give_to_owner
}

restore_into() {
    createdb "$1"
    decrypt "$2" | pg_restore --exit-on-error --no-owner --dbname="$1"
}

check() {
    local probe="restore_check"
    dropdb --if-exists --force "$probe" 2>/dev/null
    restore_into "$probe" "$1"
    local users lessons
    users="$(psql -d "$probe" -Atc 'select count(*) from core_user')"
    lessons="$(psql -d "$probe" -Atc 'select count(*) from core_lesson')"
    dropdb --force "$probe"
    log "проверка восстановлением прошла: пользователей $users, уроков $lessons"
}

# Сначала поднимаем копию рядом и только потом меняем базы местами. Битый файл
# или неверный пароль рабочую базу не тронут.
restore_db() {
    local fresh="${PGDATABASE}_restoring" old="${PGDATABASE}_before_${STAMP//-/}"
    dropdb --if-exists --force "$fresh" 2>/dev/null
    restore_into "$fresh" "$1"
    psql -d postgres -v ON_ERROR_STOP=1 -q <<SQL
select pg_terminate_backend(pid) from pg_stat_activity
 where datname = '$PGDATABASE' \g /dev/null
begin;
alter database "$PGDATABASE" rename to "$old";
alter database "$fresh" rename to "$PGDATABASE";
commit;
SQL
    log "база восстановлена, прежняя сохранена под именем $old"
}

loop() {
    trap 'exit 0' TERM INT
    local pause next
    while :; do
        # Свежей копии нет (первый запуск, сервер ночью лежал) — делаем сразу.
        # Отдельным процессом: в функции под «if» bash перестаёт
        # останавливаться на ошибках, и сбой сошёл бы за успех.
        if [ -z "$(find "$ROOT/daily" -name 'db-*.gpg' -mmin -1380)" ]; then
            if ! bash "$0" daily; then
                log "ОШИБКА, повтор через полчаса"
                sleep 1800 & wait $!
                continue
            fi
        fi
        next="$(date -d 'today 04:00' +%s)"
        [ "$next" -gt "$(date +%s)" ] || next="$(date -d 'tomorrow 04:00' +%s)"
        pause=$((next - $(date +%s)))
        sleep "$pause" & wait $!
        # Дневная копия нужна, даже если перед этим была внеочередная.
        bash "$0" daily || log "ОШИБКА, повтор сразу после паузы"
    done
}

case "${1:-}" in
    loop) loop ;;
    daily) daily ;;
    before-deploy)
        dump_db "$ROOT/before-deploy/db-$STAMP.dump.gpg"
        keep 5 "$ROOT"/before-deploy/db-*.gpg
        give_to_owner
        ;;
    check) check "$2" ;;
    restore-db) restore_db "$2" ;;
    unpack-media) decrypt "$2" | tar --extract --directory="$3" ;;
    *) echo "Не знаю команду «${1:-}», список — в начале файла" >&2; exit 2 ;;
esac
