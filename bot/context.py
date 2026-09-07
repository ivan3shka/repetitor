"""Кто пишет боту, на каком языке и в каком поясе он это читает.

На сайте за это отвечают LocaleMiddleware и UserTimezoneMiddleware. У бота
их нет, а Django рисует даты в «текущем» поясе и переводит в «текущем» языке —
это состояние процесса, а не свойство объекта. Не включишь пояс — ученик
получит расписание в UTC и придёт на урок не в тот час (§15 ТЗ).

Поэтому пояс и язык включаются здесь, одной мидлварью на весь апдейт, и
снимаются на выходе. В хендлерах об этом думать не нужно и нельзя: копипаста
`timezone.activate` по всем хендлерам — это ровно тот случай, когда где-нибудь
её забудут.
"""

import logging
from contextlib import ExitStack, contextmanager
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import BaseMiddleware
from asgiref.sync import sync_to_async
from django.utils import timezone, translation

from core import services

logger = logging.getLogger(__name__)


@contextmanager
def user_context(user):
    """Внутри блока активны язык и пояс пользователя.

    Оба `override` — обычные контекстные менеджеры Django: на выходе они
    возвращают всё как было, поэтому чужой пояс не протечёт в следующий
    апдейт.
    """
    with ExitStack() as stack:
        stack.enter_context(translation.override(user.language))
        stack.enter_context(timezone.override(_timezone_of(user)))
        yield


def _timezone_of(user):
    """Пояс пользователя. В базе оказался мусор — показываем UTC и пишем в лог.

    Ошибиться на час лучше, чем упасть на каждом сообщении.
    """
    try:
        return ZoneInfo(user.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("У пользователя %s непонятный пояс %r", user.pk, user.timezone)
        return ZoneInfo("UTC")


get_user = sync_to_async(services.user_by_telegram_id)


class UserMiddleware(BaseMiddleware):
    """Кладёт в data["user"] нашего пользователя и включает его язык и пояс.

    Вешается на dp.update внешней мидлварью — до фильтров, чтобы они уже
    видели, привязан чат или нет. Непривязанный чат — не ошибка: user=None,
    и апдейт достаётся хендлеру привязки.
    """

    async def __call__(self, handler, event, data):
        telegram_user = data.get("event_from_user")
        user = await get_user(telegram_user.id) if telegram_user else None
        data["user"] = user

        if user is None:
            return await handler(event, data)
        with user_context(user):
            return await handler(event, data)
