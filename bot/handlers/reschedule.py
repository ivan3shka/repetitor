"""Перенос и отмена урока прямо в чате. §5 и §9 ТЗ.

Две половины одного разговора. Ученик выбирает урок, потом слот, потом при
желании пишет комментарий. Репетитору то же самое приходит уведомлением из
очереди с кнопками «подтвердить» и «отклонить» — их callback_data строит
core/notifications.py, а разбирает этот модуль.

Решать, можно ли перенести и свободно ли время, здесь нечего: и то, и другое
проверяет services, причём второй раз — в момент подтверждения, внутри
транзакции (§15 ТЗ). Хендлеры только показывают кнопки и пересказывают ответ.
"""

from aiogram import F, Router
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from bot import callbacks, queries, texts
from bot.filters import IsStudent, IsTutor, Linked

router = Router(name="reschedule")
router.callback_query.filter(Linked())

# Сколько слотов показываем кнопками. Больше в сообщение не влезает, а
# полный список всегда есть в кабинете.
SLOT_LIMIT = 8


class Moving(StatesGroup):
    """Ученик выбрал слот, и бот ждёт необязательный комментарий."""

    comment = State()


class Cancelling(StatesGroup):
    """Ученик подтвердил отмену, и бот ждёт необязательную причину."""

    comment = State()


class Rejecting(StatesGroup):
    """Репетитор нажал «Отклонить», и бот ждёт комментарий ученику."""

    comment = State()


def _one_per_row(buttons):
    return InlineKeyboardMarkup(inline_keyboard=[[button] for button in buttons])


# --- Ученик ------------------------------------------------------------------


def change_keyboard(lessons):
    """Кнопки под расписанием: что изменить и что вернуть. §9 ТЗ.

    Уроки, до которых меньше суток, кнопки не получают: трогать их всё равно
    нельзя, и предлагать это — только злить (§5 ТЗ). Совсем нечего показать —
    возвращаем None, и сообщение уходит без кнопок.
    """
    buttons = []
    for lesson in lessons:
        if lesson.can_change:
            buttons.append(
                InlineKeyboardButton(
                    text=texts.change_button(lesson.label),
                    callback_data=f"resched:pick:{lesson.pk}",
                )
            )
        elif lesson.can_undo:
            buttons.append(
                InlineKeyboardButton(
                    text=texts.undo_button(lesson.label),
                    callback_data=f"resched:undo:{lesson.pk}",
                )
            )
    return _one_per_row(buttons) if buttons else None


@router.callback_query(F.data.startswith("resched:pick:"), IsStudent)
async def what_to_do(callback, user, state):
    """Урок выбран: перенести или отменить."""
    await state.clear()
    lesson_id = callbacks.number(callback.data)
    lesson = await queries.lesson_of(user, lesson_id) if lesson_id else None
    await callback.answer()
    if lesson is None:
        await callback.message.answer(texts.lesson_not_found())
        return

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        texts.what_to_do(lesson.label),
        reply_markup=_one_per_row(
            [
                InlineKeyboardButton(
                    text=gettext("Перенести"),
                    callback_data=f"resched:move:{lesson.pk}",
                ),
                InlineKeyboardButton(
                    text=gettext("Отменить"),
                    callback_data=f"resched:cancel:{lesson.pk}",
                ),
            ]
        ),
    )


@router.callback_query(F.data.startswith("resched:move:"), IsStudent)
async def show_slots(callback, user, state):
    """Свободные слоты кнопками. Список приходит из services как есть."""
    lesson_id = callbacks.number(callback.data)
    slots = (
        await queries.slot_options(user, lesson_id, SLOT_LIMIT) if lesson_id else []
    )
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    if not slots:
        await callback.message.answer(texts.no_slots())
        return

    await callback.message.answer(
        texts.pick_slot(),
        reply_markup=_one_per_row(
            [
                InlineKeyboardButton(
                    text=label, callback_data=f"resched:slot:{lesson_id}:{value}"
                )
                for value, label in slots
            ]
        ),
    )


@router.callback_query(F.data.startswith("resched:slot:"), IsStudent)
async def picked_slot(callback, state):
    """Слот выбран — спрашиваем комментарий. Сам запрос создастся следующим шагом."""
    parts = callback.data.split(":", 3)
    await callback.answer()
    if len(parts) != 4 or not parts[2].isdigit():
        await callback.message.answer(texts.bad_button())
        return

    # Само время проверит services: между показом кнопок и нажатием слот
    # могли занять, и «свободно» здесь ничего не значит.
    await state.set_state(Moving.comment)
    await state.update_data(lesson_id=int(parts[2]), slot=parts[3])
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        texts.ask_comment(),
        reply_markup=_one_per_row(
            [
                InlineKeyboardButton(
                    text=gettext("Без комментария"),
                    callback_data="resched:nocomment",
                )
            ]
        ),
    )


@router.callback_query(Moving.comment, F.data == "resched:nocomment", IsStudent)
async def move_without_comment(callback, user, state):
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await _send_move(callback.message, user, state, comment="")


@router.message(Moving.comment, F.text, Linked(), IsStudent)
async def move_with_comment(message, user, state):
    await _send_move(message, user, state, comment=message.text)


async def _send_move(message, user, state, comment):
    """Создать запрос на перенос и рассказать, что получилось."""
    data = await state.get_data()
    await state.clear()
    try:
        wanted = await queries.request_move(
            user, data.get("lesson_id"), data.get("slot"), comment=comment
        )
    except ValidationError as error:
        # Чаще всего это занятый слот: пока человек писал, время заняли (§15 ТЗ).
        await message.answer("\n".join(str(item) for item in error.messages))
        return

    if wanted is None:
        await message.answer(texts.lesson_not_found())
        return
    await message.answer(texts.move_requested(wanted))


@router.callback_query(F.data.startswith("resched:cancel:"), IsStudent)
async def confirm_cancel(callback, user, state):
    """Отмена — вещь заметная, поэтому переспрашиваем."""
    await state.clear()
    lesson_id = callbacks.number(callback.data)
    lesson = await queries.lesson_of(user, lesson_id) if lesson_id else None
    await callback.answer()
    if lesson is None:
        await callback.message.answer(texts.lesson_not_found())
        return

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        texts.confirm_cancel(lesson.label),
        reply_markup=_one_per_row(
            [
                InlineKeyboardButton(
                    text=gettext("Да, отменить"),
                    callback_data=f"resched:cancelok:{lesson.pk}",
                ),
                InlineKeyboardButton(
                    text=gettext("Нет, оставить"), callback_data="resched:keep"
                ),
            ]
        ),
    )


@router.callback_query(F.data.startswith("resched:cancelok:"), IsStudent)
async def ask_cancel_reason(callback, user, state):
    """Отмену подтвердили — спрашиваем причину. Сам урок отменит следующий шаг.

    Причину спрашиваем так же, как комментарий к переносу и как кабинет:
    репетитору важно знать, что случилось, а необязательной её делает кнопка
    «Без причины» (§5 ТЗ).

    Урок проверяем прямо здесь, до вопроса: чужой или несуществующий урок
    не должен уводить в разговор, который всё равно кончится ничем.
    """
    lesson_id = callbacks.number(callback.data)
    lesson = await queries.lesson_of(user, lesson_id) if lesson_id else None
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    if lesson is None:
        await callback.message.answer(texts.lesson_not_found())
        return

    await state.set_state(Cancelling.comment)
    await state.update_data(lesson_id=lesson.pk)
    await callback.message.answer(
        texts.ask_cancel_reason(),
        reply_markup=_one_per_row(
            [
                InlineKeyboardButton(
                    text=gettext("Без причины"),
                    callback_data="resched:nocomment",
                )
            ]
        ),
    )


@router.callback_query(Cancelling.comment, F.data == "resched:nocomment", IsStudent)
async def cancel_without_reason(callback, user, state):
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await _send_cancel(callback.message, user, state, comment="")


@router.message(Cancelling.comment, F.text, Linked(), IsStudent)
async def cancel_with_reason(message, user, state):
    await _send_cancel(message, user, state, comment=message.text)


async def _send_cancel(message, user, state, comment):
    """Отменить урок и предложить вернуть его обратно.

    Отмена ученика применяется сразу, решения репетитора не ждёт (§5 ТЗ).
    """
    data = await state.get_data()
    await state.clear()
    lesson_id = data.get("lesson_id")
    if lesson_id is None:
        await message.answer(texts.lesson_not_found())
        return
    try:
        label = await queries.cancel_lesson(user, lesson_id, comment=comment)
    except ValidationError as error:
        await message.answer("\n".join(str(item) for item in error.messages))
        return

    if label is None:
        await message.answer(texts.lesson_not_found())
        return
    await message.answer(
        texts.cancelled(label),
        reply_markup=_one_per_row(
            [
                InlineKeyboardButton(
                    text=gettext("Вернуть урок"),
                    callback_data=f"resched:undo:{lesson_id}",
                )
            ]
        ),
    )


@router.callback_query(F.data.startswith("resched:undo:"), IsStudent)
async def do_undo(callback, user):
    """Отмена отмены: пока до урока больше суток и слот свободен (§5 ТЗ)."""
    lesson_id = callbacks.number(callback.data)
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    if lesson_id is None:
        await callback.message.answer(texts.lesson_not_found())
        return
    try:
        label = await queries.undo_cancel(user, lesson_id)
    except ValidationError as error:
        await callback.message.answer("\n".join(str(item) for item in error.messages))
        return

    if label is None:
        await callback.message.answer(texts.lesson_not_found())
        return
    await callback.message.answer(texts.uncancelled(label))


@router.callback_query(F.data == "resched:keep", IsStudent)
async def keep_lesson(callback, state):
    await state.clear()
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(gettext("Хорошо, всё остаётся как есть."))


# --- Репетитор ---------------------------------------------------------------


@router.callback_query(F.data.startswith("resched:ok:"), IsTutor)
async def approve(callback, user, state):
    """«Подтвердить» под уведомлением о запросе.

    Слот проверяется заново внутри services: пока уведомление ждало ответа,
    время мог занять кто-то другой (§15 ТЗ).
    """
    await state.clear()
    request_id = callbacks.number(callback.data)
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    if request_id is None:
        await callback.message.answer(texts.already_resolved())
        return
    try:
        answer = await queries.resolve_reschedule(user, request_id, approved=True)
    except ValidationError as error:
        await callback.message.answer("\n".join(str(item) for item in error.messages))
        return

    await callback.message.answer(answer or texts.already_resolved())


@router.callback_query(F.data.startswith("resched:no:"), IsTutor)
async def ask_reject_comment(callback, state):
    """«Отклонить» — сначала комментарий, ученику важно знать почему."""
    request_id = callbacks.number(callback.data)
    summary = await queries.reschedule_summary(request_id) if request_id else None
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    if summary is None:
        await callback.message.answer(texts.already_resolved())
        return

    await state.set_state(Rejecting.comment)
    await state.update_data(request_id=request_id)
    await callback.message.answer(
        f"{summary}\n\n{texts.ask_reject_comment()}",
        reply_markup=_one_per_row(
            [
                InlineKeyboardButton(
                    text=gettext("Без комментария"),
                    callback_data="resched:nocomment",
                )
            ]
        ),
    )


@router.callback_query(Rejecting.comment, F.data == "resched:nocomment", IsTutor)
async def reject_without_comment(callback, user, state):
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await _send_reject(callback.message, user, state, comment="")


@router.message(Rejecting.comment, F.text, Linked(), IsTutor)
async def reject_with_comment(message, user, state):
    await _send_reject(message, user, state, comment=message.text)


async def _send_reject(message, user, state, comment):
    data = await state.get_data()
    await state.clear()
    try:
        answer = await queries.resolve_reschedule(
            user, data.get("request_id"), approved=False, comment=comment
        )
    except ValidationError as error:
        await message.answer("\n".join(str(item) for item in error.messages))
        return

    await message.answer(answer or texts.already_resolved())
