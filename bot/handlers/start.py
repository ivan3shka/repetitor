"""/start, /menu и привязка чата к аккаунту по коду из кабинета. §9 ТЗ."""

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import LinkPreviewOptions, ReplyKeyboardRemove
from django.utils.translation import gettext

from bot import menu, queries
from bot.context import user_context
from bot.filters import Linked, MenuButton, NotLinked
from core import services
from core.services import TelegramLinkError

router = Router(name="start")
# Отдельный роутер: он ловит вообще всё, что приходит от непривязанного чата.
# Фильтр на роутере обязателен — иначе он съел бы и сообщения учеников.
link_router = Router(name="link")
link_router.message.filter(NotLinked())


def ask_for_code():
    """Что сказать тому, кого мы не знаем. Всегда одно и то же — так понятнее."""
    return gettext(
        "Я вас пока не знаю.\n\n"
        "Откройте кабинет → Профиль → «Подключить Telegram» и пришлите мне код. "
        "Он живёт 15 минут.\n\n"
        "Не можете войти — напишите репетитору, он выдаст новый пароль."
    )


def menu_text(user):
    """Короткая подсказка над клавиатурой."""
    if user.is_tutor:
        return gettext("Что показать?")
    return gettext("Что дальше?")


async def show_menu_to(message, user):
    with user_context(user):
        await message.answer(menu_text(user), reply_markup=menu.for_user(user))


async def greet(message, user):
    """Поздороваться так, как этому человеку положено по роли."""
    with user_context(user):
        if user.is_tutor:
            text = gettext(
                "Здравствуйте! Это бот кабинета.\n\n"
                "Сюда придут работы и вопросы учеников. Чтобы ответить, "
                "нажмите на сообщение ученика и выберите «Ответить»."
            )
        else:
            text = gettext(
                "Здравствуйте, %(name)s! Всё на месте.\n\n"
                "Здесь расписание, домашка и связь с репетитором. "
                "Если запутались — нажмите «Меню»."
            ) % {"name": user.get_short_name()}
        await message.answer(text, reply_markup=menu.for_user(user))


# Стоит раньше обычного /start: кнопка «попросить ссылку у бота» на странице
# входа присылает «/start password».
@router.message(CommandStart(deep_link=True, magic=F.args == "password"))
@router.message(Command("password"))
async def reset_password(message, user, state):
    """Забыли пароль: одноразовая ссылка в привязанный чат. §13 ТЗ."""
    await state.clear()
    if message.chat.type != "private":
        # В группе ссылку увидели бы все.
        await message.answer(gettext("Напишите мне это в личные сообщения."))
        return
    if user is None:
        # Код привязки берут в кабинете, а человек в него как раз и не попадает.
        await message.answer(
            gettext(
                "Этот чат не подключён к кабинету, поэтому сменить пароль здесь "
                "нельзя. Напишите репетитору, он выдаст новый."
            )
        )
        return
    url = await queries.password_reset_url(user)
    await message.answer(
        gettext(
            "Придумайте новый пароль по этой ссылке. Она работает 15 минут и "
            "один раз, никому её не пересылайте.\n\n%(url)s"
        )
        % {"url": url},
        # Без превью: ссылка ведёт на смену пароля, открывать её незачем никому,
        # кроме самого человека.
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


@router.message(CommandStart())
async def start(message, user, state):
    """Привязан — меню, не привязан — просим код из кабинета."""
    await state.clear()
    if user is None:
        await message.answer(ask_for_code(), reply_markup=ReplyKeyboardRemove())
        return
    await greet(message, user)


@router.message(Command("menu"), Linked())
@router.message(MenuButton(menu.MENU), Linked())
async def show_menu(message, user, state):
    """Выход из любого тупика: работает в любом состоянии и у любой роли.

    Начатый шаг (отзыв, отправка работы) при этом отменяется — человек
    попросил меню, значит, передумал.
    """
    await state.clear()
    await show_menu_to(message, user)


@router.message(F.text.startswith("/"), Linked())
async def unknown_command(message, user, state):
    """Команда, которой нет. Отвечаем меню, а не молчанием.

    Стоит после /start и /menu, поэтому забирает только остальные команды.
    """
    await state.clear()
    await message.answer(gettext("Такой команды нет. Вот что я умею:"))
    await show_menu_to(message, user)


def _looks_like_code(text):
    """Похоже на код привязки, а не на обычное сообщение.

    Нужно только чтобы выбрать текст ответа: на «привет» отвечать «код не
    подошёл» — значит запутать человека ещё сильнее.
    """
    text = text.strip()
    return len(text) == services.TELEGRAM_CODE_LENGTH and text.isalnum()


@link_router.message()
async def try_link(message, state):
    """Всё от непривязанного чата — это либо код, либо просьба о помощи."""
    await state.clear()
    if not message.text or not _looks_like_code(message.text):
        await message.answer(ask_for_code(), reply_markup=ReplyKeyboardRemove())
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
