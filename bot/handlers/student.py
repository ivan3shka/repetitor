"""Кнопки меню ученика: расписание, домашка, кабинет. §9 ТЗ."""

from urllib.parse import urljoin

from aiogram import Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext

from bot import menu, queries
from bot.filters import IsStudent, Linked, MenuButton
from bot.handlers.reschedule import change_keyboard

router = Router(name="student")
router.message.filter(Linked(), IsStudent)


@router.message(MenuButton(menu.SCHEDULE))
async def schedule(message, user, state):
    # Нажатие на кнопку меню отменяет незаконченный отзыв или отправку:
    # человек передумал, и следующий его текст — уже не ответ на вопрос бота.
    await state.clear()
    # Под списком — кнопки «изменить» у тех уроков, которые ещё можно
    # перенести или отменить. Разговор продолжает роутер reschedule (§9 ТЗ).
    lessons = await queries.changeable_lessons(user)
    await message.answer(
        await queries.schedule_text(user), reply_markup=change_keyboard(lessons)
    )


@router.message(MenuButton(menu.HOMEWORK))
async def homework(message, user, state):
    await state.clear()
    await message.answer(await queries.homework_text(user))


@router.message(MenuButton(menu.CABINET))
async def cabinet(message, state):
    await state.clear()
    await message.answer(
        gettext("Кабинет: расписание целиком, история домашек и отзыв."),
        reply_markup=_cabinet_keyboard(),
    )


def _cabinet_keyboard():
    """Кнопка «Открыть кабинет».

    Mini App телеграм открывает только по https. На локальной машине сайт
    живёт по http, и там это просто ссылка — иначе кнопка не отправится.
    """
    url = urljoin(settings.SITE_URL, reverse("cabinet"))
    text = gettext("Открыть кабинет")
    if url.startswith("https://"):
        button = InlineKeyboardButton(text=text, web_app=WebAppInfo(url=url))
    else:
        button = InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardMarkup(inline_keyboard=[[button]])
