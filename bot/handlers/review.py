"""Отзыв: звёзды кнопками, потом текст, потом кто пишет и подписываться ли. §9 ТЗ."""

from aiogram import F, Router
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from bot import callbacks, menu, queries, texts
from bot.filters import IsStudent, Linked, MenuButton
from core.choices import AuthorRole

# Оценка бывает только такой. Всё остальное в callback_data — подделка.
RATINGS = range(1, 6)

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
                for n in RATINGS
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
    rating = callbacks.number(callback.data, allowed=RATINGS)
    if rating is None:
        await callback.answer()
        await callback.message.answer(texts.bad_button())
        return

    await state.update_data(rating=rating)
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
    author_role = callbacks.choice(callback.data, AuthorRole.values)
    if author_role is None:
        await callback.answer()
        await callback.message.answer(texts.bad_button())
        return

    await state.update_data(author_role=author_role)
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
    rating = data.get("rating")
    text = data.get("text")
    await callback.answer()
    if rating is None or not text:
        # Шаг потерялся: бот перезапустили посреди разговора.
        await state.clear()
        await callback.message.answer(texts.bad_button())
        return

    try:
        await queries.create_review(
            student=user,
            rating=rating,
            text=text,
            author_role=data.get("author_role", AuthorRole.STUDENT),
            is_anonymous=callbacks.tail(callback.data) == "yes",
        )
    except ValidationError as error:
        # Слишком часто или значение не прошло проверку — правила те же,
        # что и у формы в кабинете, и текст берём оттуда же.
        await state.clear()
        await callback.message.answer("\n".join(str(item) for item in error.messages))
        return

    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        gettext(
            "Спасибо! Отзыв сохранён. На сайте он появится после того, "
            "как репетитор его посмотрит."
        )
    )
