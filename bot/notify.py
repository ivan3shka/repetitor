"""Сообщения второй стороне прямо из бота.

ВРЕМЕННО. По §10 ТЗ уведомления идут через таблицу Notification: очередь
разбирается раз в пять минут, у каждой записи есть отметка об отправке, и
ничего не теряется, пока бот лежал. Эта очередь появится на шаге 7 и заменит
модуль целиком.

Пока её нет, без этих двух сообщений не работает главное требование §9:
репетитор отвечает ученику реплаем — а реплаить не на что. Поэтому бот сам
пересылает то, что сам же и принял, ровно один раз, в момент обработки
апдейта.

Ученик в письме репетитору помечен как «#42» — по этой пометке реплай и
находит, чью ленту продолжать.
"""

import logging
import re

from aiogram.exceptions import TelegramAPIError
from django.utils.translation import gettext

from bot import queries
from bot.context import user_context

logger = logging.getLogger(__name__)

# Пометка ученика в сообщении репетитору и её разбор в ответ.
STUDENT_MARK = re.compile(r"#(\d+)")


def student_id_from(message):
    """Чью ленту продолжает этот реплай. None — пометки нет."""
    if message is None:
        return None
    found = STUDENT_MARK.search(message.text or message.caption or "")
    return int(found.group(1)) if found else None


async def _send(bot, chat_id, text):
    try:
        await bot.send_message(chat_id, text)
        return True
    except TelegramAPIError as error:
        # Бота заблокировали или чат удалён. В кабинете сообщение всё равно
        # лежит, поэтому падать из-за этого нельзя.
        logger.warning("Не отправилось в чат %s: %s", chat_id, error)
        return False


async def tutor_about_message(bot, student, text="", files=0):
    """Сказать репетитору, что ученик прислал работу или вопрос."""
    tutor = await queries.get_tutor()
    if tutor is None or tutor.telegram_id is None:
        return False

    with user_context(tutor):
        lines = [
            gettext("Сообщение в ленте · %(name)s · #%(id)s")
            % {"name": student.full_name, "id": student.pk}
        ]
        if text:
            lines += ["", text]
        if files:
            lines.append(gettext("Вложений: %(count)d") % {"count": files})
        lines += ["", gettext("Ответьте на это сообщение, чтобы написать ученику.")]
    return await _send(bot, tutor.telegram_id, "\n".join(lines))


async def student_about_reply(bot, student, text="", files=0):
    """Показать ученику ответ репетитора, если Telegram у него подключён."""
    if student.telegram_id is None:
        return False

    with user_context(student):
        lines = [gettext("Ответ репетитора:")]
        if text:
            lines += ["", text]
        if files:
            lines.append(gettext("Вложений: %(count)d") % {"count": files})
    return await _send(bot, student.telegram_id, "\n".join(lines))
