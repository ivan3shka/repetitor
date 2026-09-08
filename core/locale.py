"""Язык, часовой пояс и формат времени читателя.

Django рисует даты в «текущем» поясе и переводит в «текущем» языке, а это
состояние потока, а не свойство объекта. На сайте его ставят мидлвари, в боте —
UserMiddleware, а очередь уведомлений работает вообще без запроса: там текст
готовится для конкретного человека, и включать его язык и пояс приходится
руками. Чтобы это делалось одинаково во всех трёх местах, оно живёт здесь.
"""

import logging
from contextlib import ExitStack, contextmanager
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone, translation
from django.utils.formats import date_format

logger = logging.getLogger(__name__)

# «вторник, 9 сентября, 17:00» — привычный для человека порядок.
WHEN = "l, j E, H:i"
DAY = "j E"


def timezone_of(user):
    """Пояс пользователя. В базе оказался мусор — показываем UTC и пишем в лог.

    Ошибиться на час лучше, чем упасть на каждом сообщении.
    """
    try:
        return ZoneInfo(user.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("У пользователя %s непонятный пояс %r", user.pk, user.timezone)
        return ZoneInfo("UTC")


@contextmanager
def user_context(user):
    """Внутри блока активны язык и пояс пользователя.

    Оба `override` — обычные контекстные менеджеры Django: на выходе они
    возвращают всё как было, поэтому чужой пояс не протечёт дальше.
    """
    with ExitStack() as stack:
        stack.enter_context(translation.override(user.language))
        stack.enter_context(timezone.override(timezone_of(user)))
        yield


def when(moment):
    """Момент времени словами, в поясе читателя."""
    return date_format(timezone.localtime(moment), WHEN)


def day(moment):
    """Только дата: «9 сентября»."""
    return date_format(timezone.localtime(moment), DAY)
