"""Кто пишет боту, на каком языке и в каком поясе он это читает.

На сайте за это отвечают LocaleMiddleware и UserTimezoneMiddleware. У бота
их нет, а Django рисует даты в «текущем» поясе и переводит в «текущем» языке —
это состояние процесса, а не свойство объекта. Не включишь пояс — ученик
получит расписание в UTC и придёт на урок не в тот час (§15 ТЗ).

Поэтому пояс и язык включаются здесь, одной мидлварью на весь апдейт, и
снимаются на выходе. В хендлерах об этом думать не нужно и нельзя: копипаста
`timezone.activate` по всем хендлерам — это ровно тот случай, когда где-нибудь
её забудут. Сам переключатель общий на весь проект и лежит в core/locale.py:
тем же самым занимается очередь уведомлений, когда готовит текст для человека.
"""

from aiogram import BaseMiddleware
from asgiref.sync import sync_to_async

from core import services
from core.locale import user_context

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
