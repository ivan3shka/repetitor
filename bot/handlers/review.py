"""Отзыв: звёзды кнопками, потом текст, потом кто пишет и подписываться ли. §9 ТЗ."""

from aiogram import F, Router
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.utils.translation import gettext

from bot import menu, queries
from bot.filters import IsStudent, Linked, MenuButton
from core.choices import AuthorRole

router = Router(name="review")
router.message.filter(Linked(), IsStudent)
router.callback_query.filter(Linked(), IsStudent)


class Leaving(StatesGroup):
    """Шаги отзыва. Состояние живёт в памяти процесса и переживает только его."""

    rating = State()
    text = State()
    author = State()
    anonymity = State()


def _stars_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="★" * n, callback_data=f"review:rate:{n}")
                for n in range(1, 6)
            ]
        ]
    )


@router.message(MenuButton(menu.REVIEW))
async def start_review(message, state):
    await state.set_state(Leaving.rating)
    await message.answer(
        gettext("Как оцените занятия?"), reply_markup=_stars_keyboard()
    )


@router.callback_query(Leaving.rating, F.data.startswith("review:rate:"))
async def got_rating(callback, state):
    await state.update_data(rating=int(callback.data.rsplit(":", 1)[1]))
    await state.set_state(Leaving.text)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        gettext("Спасибо. Напишите пару слов — что понравилось, что нет.")
    )
    await callback.answer()


@router.message(Leaving.text, F.text)
async def got_text(message, state):
    await state.update_data(text=message.text)
    await state.set_state(Leaving.author)
    await message.answer(
        gettext("Кто пишет отзыв?"),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=gettext("Я ученик"),
                        callback_data=f"review:author:{AuthorRole.STUDENT}",
                    ),
                    InlineKeyboardButton(
                        text=gettext("Я родитель"),
                        callback_data=f"review:author:{AuthorRole.PARENT}",
                    ),
                ]
            ]
        ),
    )


@router.message(Leaving.text)
async def need_text(message):
    """В этом шаге ждём именно текст: фото в отзыв не годится."""
    await message.answer(gettext("Напишите отзыв текстом, пожалуйста."))


@router.callback_query(Leaving.author, F.data.startswith("review:author:"))
async def got_author(callback, state):
    await state.update_data(author_role=callback.data.rsplit(":", 1)[1])
    await state.set_state(Leaving.anonymity)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        gettext("Публиковать с именем или анонимно?"),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=gettext("С именем"), callback_data="review:anon:no"
                    ),
                    InlineKeyboardButton(
                        text=gettext("Анонимно"), callback_data="review:anon:yes"
                    ),
                ]
            ]
        ),
    )
    await callback.answer()


@router.callback_query(Leaving.anonymity, F.data.startswith("review:anon:"))
async def save(callback, user, state):
    data = await state.get_data()
    await queries.create_review(
        student=user,
        rating=data["rating"],
        text=data["text"],
        author_role=data.get("author_role", AuthorRole.STUDENT),
        is_anonymous=callback.data.rsplit(":", 1)[1] == "yes",
    )
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        gettext(
            "Спасибо! Отзыв сохранён. На сайте он появится после того, "
            "как репетитор его посмотрит."
        )
    )
    await callback.answer()
