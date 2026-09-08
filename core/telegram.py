"""Отправка сообщения в Telegram. Единственный путь наружу (§10 ТЗ).

Раньше бот пересылал уведомления сам, прямо в момент обработки апдейта. Теперь
всё уходит только отсюда и только из очереди: два пути отправки — это дубли у
получателя и потерянные сообщения, когда бот лежит.

Здесь не aiogram, а обычный POST из стандартной библиотеки. Очередь разбирает
синхронная management-команда, и заводить ради одного запроса асинхронный
клиент с циклом событий незачем: aiogram остаётся там, где он нужен, — в
long polling бота.
"""

import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
TIMEOUT = 10


def send_message(chat_id, text):
    """Отправить текст в чат.

    Возвращает пустую строку, если ушло, иначе — описание ошибки. Исключений
    не бросает: очередь должна пережить и отвалившуюся сеть, и заблокированного
    бота, и разобрать остальные уведомления.
    """
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        return "TELEGRAM_BOT_TOKEN пуст — отправлять некому"

    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    request = urllib.request.Request(
        API_URL.format(token=token),
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        # 403 — бота заблокировали, 400 — чат удалён. Тело ответа объясняет,
        # что именно случилось, и его стоит сохранить в очереди.
        return _describe(error)
    except (urllib.error.URLError, OSError, ValueError) as error:
        return str(error)

    if not answer.get("ok"):
        return answer.get("description", "Telegram не принял сообщение")
    return ""


def _describe(error):
    """Достать из ответа телеграма человеческое объяснение отказа."""
    try:
        body = json.loads(error.read().decode("utf-8"))
    except (ValueError, OSError):
        return f"HTTP {error.code}"
    return body.get("description", f"HTTP {error.code}")
