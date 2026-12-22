"""Бот сломался на чьём-то сообщении: ответить человеку и сказать репетитору.

Без этого aiogram писал ошибку в лог, а ученик не получал ничего и считал,
что бот его услышал.
"""

import logging

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from asgiref.sync import sync_to_async
from django.utils.translation import gettext

from core import alerts, services
from core.locale import user_context

logger = logging.getLogger(__name__)

_notify_tutor = sync_to_async(alerts.notify_tutor)
_get_user = sync_to_async(services.user_by_telegram_id)

# Так телеграм отвечает на второе нажатие той же кнопки и на нажатие старой.
# Первое нажатие уже сработало, пугать человека нечем.
HARMLESS = ("message is not modified", "query is too old")


async def report(message, error):
    """Записать ошибку в лог и поставить репетитору сообщение о ней."""
    logger.error(message, exc_info=error)
    try:
        await _notify_tutor(message, error)
    except Exception:
        # Скорее всего, лежит база. В логе ошибка уже есть.
        logger.exception("Не удалось сообщить репетитору о сбое")


async def on_error(event, bot):
    """Сюда aiogram отдаёт всё, что хендлеры не поймали."""
    error = event.exception
    if isinstance(error, TelegramBadRequest) and any(
        text in str(error).lower() for text in HARMLESS
    ):
        logger.info("Повторное нажатие кнопки: %s", error)
        return True

    await report("Бот не смог обработать сообщение", error)

    source = event.update.message or event.update.callback_query
    if source is None or source.from_user is None:
        return True
    try:
        await bot.send_message(source.from_user.id, await _apology(source.from_user.id))
    except TelegramAPIError as failure:
        logger.warning("Не удалось ответить об ошибке: %s", failure)
    return True


async def _apology(telegram_id):
    """Текст на языке человека. Языковая мидлварь к этому моменту уже вышла."""
    text = "Что-то сломалось, и я не смог это обработать. Попробуйте ещё раз через минуту."
    try:
        user = await _get_user(telegram_id)
    except Exception:
        return text
    if user is None:
        return text
    with user_context(user):
        return gettext(
            "Что-то сломалось, и я не смог это обработать. Попробуйте ещё раз через минуту."
        )
