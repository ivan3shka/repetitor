"""/start и привязка чата к аккаунту по коду из кабинета. §9 ТЗ."""

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import ReplyKeyboardRemove
from django.utils.translation import gettext

from bot import menu, queries
from bot.filters import NotLinked
from bot.context import user_context
from core.services import TelegramLinkError

router = Router(name="start")
# Отдельный роутер: он ловит вообще всё, что приходит от непривязанного чата.
# Фильтр на роутере обязателен — иначе он съел бы и сообщения учеников.
link_router = Router(name="link")
link_router.message.filter(NotLinked())


async def greet(message, user):
    """Поздороваться так, как этому человеку положено по роли."""
    with user_context(user):
        if user.is_tutor:
            text = gettext(
                "Здравствуйте! Это бот кабинета.\n\n"
                "Сюда придут работы и вопросы учеников. Чтобы ответить, "
                "ответьте реплаем на сообщение о письме ученика."
            )
            await message.answer(text, reply_markup=ReplyKeyboardRemove())
            return

        text = gettext(
            "Здравствуйте, %(name)s! Всё на месте.\n\n"
            "Здесь расписание, домашка и связь с репетитором."
        ) % {"name": user.get_short_name()}
        await message.answer(text, reply_markup=menu.main_menu())


@router.message(CommandStart())
async def start(message, user, state):
    """Привязан — меню, не привязан — просим код из кабинета."""
    await state.clear()
    if user is None:
        await message.answer(
            gettext(
                "Здравствуйте! Чтобы я узнал вас, пришлите код из кабинета.\n\n"
                "Кабинет → Профиль → «Подключить Telegram». Код живёт 15 минут."
            ),
            reply_markup=ReplyKeyboardRemove(),
        )
        return
    await greet(message, user)


@link_router.message()
async def try_link(message, state):
    """Любое сообщение от непривязанного чата считаем кодом привязки."""
    await state.clear()
    if not message.text:
        await message.answer(
            gettext("Сначала пришлите код из кабинета — он живёт 15 минут.")
        )
        return

    telegram_user = message.from_user
    try:
        user = await queries.link_telegram(
            message.text, telegram_user.id, telegram_user.username or ""
        )
    except TelegramLinkError as error:
        # Текст ошибки готовит services — боту тут решать нечего.
        await message.answer(str(error))
        return

    await greet(message, user)
