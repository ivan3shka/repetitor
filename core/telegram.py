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
import uuid

from django.conf import settings

logger = logging.getLogger(__name__)

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
DOCUMENT_URL = "https://api.telegram.org/bot{token}/sendDocument"
TIMEOUT = 10
# Файл до 50 МБ с домашнего интернета уходит минутами.
DOCUMENT_TIMEOUT = 300


class SendError(str):
    """Описание отказа, по которому видно, есть ли смысл пробовать ещё раз.

    Обычная строка с двумя пометками, поэтому тем, кому нужен только текст
    (бэкапы), разбираться в них не приходится.
    """

    # Писать в этот чат больше нельзя: бота заблокировали или чат удалён.
    chat_gone = False
    # Телеграм не примет именно это сообщение, сколько ни повторяй.
    refused = False


def send_message(chat_id, text, buttons=()):
    """Отправить текст в чат, при необходимости с кнопками под ним.

    `buttons` — пары (подпись, callback_data). Нажатие на такую кнопку придёт
    боту обычным callback_query: очередь отправляет, а разбирает нажатие уже
    он (§9 ТЗ).

    Возвращает пустую строку, если ушло, иначе — описание ошибки. Исключений
    не бросает: очередь должна пережить и отвалившуюся сеть, и заблокированного
    бота, и разобрать остальные уведомления.
    """
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        return "TELEGRAM_BOT_TOKEN пуст — отправлять некому"

    message = {"chat_id": chat_id, "text": text}
    if buttons:
        # Кнопки в один ряд: их всегда две-три, переносить нечего.
        message["reply_markup"] = {
            "inline_keyboard": [
                [{"text": label, "callback_data": data} for label, data in buttons]
            ]
        }
    payload = json.dumps(message).encode("utf-8")
    request = urllib.request.Request(
        API_URL.format(token=token),
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    return _call(request, TIMEOUT)


def send_document(chat_id, path, caption=""):
    """Отправить файл с диска. Нужен бэкапам; предел Telegram — 50 МБ.

    Ответ такой же, как у send_message: пустая строка или описание ошибки.
    """
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        return "TELEGRAM_BOT_TOKEN пуст — отправлять некому"

    # multipart/form-data руками: в стандартной библиотеке сборщика нет, а
    # ради одного запроса подключать requests незачем.
    boundary = uuid.uuid4().hex
    fields = "".join(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in (("chat_id", chat_id), ("caption", caption))
    )
    head = (
        f"{fields}--{boundary}\r\n"
        f'Content-Disposition: form-data; name="document"; filename="{path.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    )
    try:
        content = path.read_bytes()
    except OSError as error:
        return str(error)
    request = urllib.request.Request(
        DOCUMENT_URL.format(token=token),
        data=head.encode() + content + f"\r\n--{boundary}--\r\n".encode(),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    return _call(request, DOCUMENT_TIMEOUT)


def _call(request, timeout):
    """Выполнить запрос к Telegram. Пустая строка — успех, иначе ошибка."""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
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
    """Достать из ответа телеграма объяснение отказа и понять, навсегда ли он.

    Навсегда — 403 и 400. Остальное (429 «слишком часто», 5xx, 401 после смены
    токена) чинится само или руками, и отправку стоит повторить.
    """
    try:
        body = json.loads(error.read().decode("utf-8"))
    except (ValueError, OSError):
        body = {}
    result = SendError(body.get("description") or f"HTTP {error.code}")
    result.chat_gone = error.code == 403 or (
        error.code == 400 and "chat not found" in result.lower()
    )
    result.refused = error.code == 400 and not result.chat_gone
    return result
