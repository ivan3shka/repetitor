#!/bin/sh
# Запускается образом nginx перед стартом сервера.
#
# Без файла сертификата nginx не поднимется, а сертификат не получить без
# поднятого nginx. Поэтому, пока его нет, оставляем один порт 80.
set -e

if [ ! -f /etc/letsencrypt/live/site/fullchain.pem ]; then
    echo "Сертификата ещё нет, https выключен. Дальше — ./scripts/https.sh"
    rm -f /etc/nginx/conf.d/https.conf
fi

# Продлённый сертификат nginx сам не перечитывает: напоминаем раз в 6 часов.
(while sleep 21600; do nginx -s reload; done) &
