"""Всё, что не разобрали остальные хендлеры. Молчать бот не должен никогда.

Раньше непонятное сообщение или устаревшая кнопка просто пропадали: человек
писал и не получал ничего в ответ. Здесь на любое такое сообщение приходит
короткий вопрос с кнопками — что сделать дальше.
"""

from aiogram import F, Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.utils.translation import gettext

from bot import menu, notify, queries
from bot.filters import IsStudent, IsTutor, Linked
from bot.handlers.start import ask_for_code, menu_text, show_menu_to

router = Router(name="fallback")


def _choices(with_send):
    """Кнопки под вопросом «что сделать?».

    «Отправить» показываем только если есть что отправлять: под фотографией
    или стикером эта кнопка бессмысленна.
    """
    rows = []
    if with_send:
        rows.append(
            [
                InlineKeyboardButton(
                    text=gettext("Да, отправить"), callback_data="ask:send"
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=gettext("Расписание"), callback_data="ask:schedule"
            ),
            InlineKeyboardButton(text=gettext("Меню"), callback_data="ask:menu"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Linked(), IsStudent)
async def student_lost(message, state):
    """Ученик написал что-то мимо кнопок. Спрашиваем, что он хотел.

    Текст запоминаем: если это был вопрос репетитору, отправим его по кнопке,
    и переписывать заново не придётся.
    """
    text = (message.text or message.caption or "").strip()
    await state.update_data(pending_text=text)

    if text:
        question = gettext("Отправить это репетитору?")
    else:
        question = gettext("Не понял. Что нужно?")
    await message.answer(question, reply_markup=_choices(with_send=bool(text)))


@router.message(Linked(), IsTutor)
async def tutor_lost(message, user):
    """Репетитор написал в пустоту: напоминаем, как отвечать и что есть в меню."""
    await message.answer(
        gettext(
            "Чтобы ответить ученику, нажмите на его сообщение и выберите «Ответить».\n\n"
            "Ещё умею: непрочитанные, расписание на сегодня и завтра, список учеников."
        ),
        reply_markup=menu.for_user(user),
    )


@router.callback_query(F.data == "ask:send", Linked(), IsStudent)
async def send_pending(callback, user, state, bot):
    """«Да, отправить» — кладём в ленту то, что человек уже написал."""
    data = await state.get_data()
    text = (data.get("pending_text") or "").strip()
    await callback.answer()
    if not text:
        await callback.message.answer(gettext("Напишите вопрос ещё раз — отправлю."))
        return

    await queries.post_to_thread(user, text=text)
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(gettext("Отправил. Ответ придёт сюда же."))
    await notify.tutor_about_message(bot, user, text=text)


@router.callback_query(F.data == "ask:schedule", Linked(), IsStudent)
async def show_schedule(callback, user, state):
    await callback.answer()
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(await queries.schedule_text(user))


@router.callback_query(F.data == "ask:menu", Linked())
async def show_menu(callback, user, state):
    await callback.answer()
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await show_menu_to(callback.message, user)


@router.callback_query()
async def stale_button(callback, user, state):
    """Кнопка из старого сообщения: после перезапуска бот про неё не помнит.

    Без этого хендлера в телеграме крутились бы «часики», и человек не понял
    бы, нажалось вообще или нет.
    """
    await callback.answer()
    await state.clear()
    if callback.message is None:
        return
    if user is None:
        await callback.message.answer(ask_for_code())
        return
    await callback.message.answer(
        gettext("Эта кнопка уже не работает."), reply_markup=menu.for_user(user)
    )
