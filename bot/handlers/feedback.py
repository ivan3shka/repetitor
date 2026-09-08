"""Отправить работу или вопрос. Всё уходит в ту же ленту, что и на сайте. §9 ТЗ."""

from aiogram import F, Router
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from bot import attachments, callbacks, menu, queries, texts
from bot.albums import AlbumMiddleware
from bot.filters import IsStudent, Linked, MenuButton

router = Router(name="feedback")
router.message.filter(Linked(), IsStudent)
router.callback_query.filter(Linked(), IsStudent)
# Альбом из нескольких фото придёт в хендлер одной пачкой (§15 ТЗ).
router.message.middleware(AlbumMiddleware())

# Сколько домашек предлагаем в кнопках. Больше — и список не помещается.
CHOICE_LIMIT = 5

# Вложение любого вида. Файл и фотография уходят в ленту всегда: с ними
# понятно, что человек прислал работу. Остальное не примем, но скажем об этом.
MEDIA = F.photo | F.document | F.video | F.voice | F.audio | F.video_note | F.animation


class Sending(StatesGroup):
    """Ученик нажал «Отправить работу или вопрос» и мы ждём, что он пришлёт.

    Без этого состояния бот не отличает «вот моя работа» от «а когда урок?» —
    и молча кладёт в ленту любую случайную фразу.
    """

    waiting = State()


@router.message(MenuButton(menu.SEND))
async def ask(message, user, state):
    """Спросить, к чему отнести отправку: к домашке или это просто вопрос."""
    await state.set_state(Sending.waiting)
    options = await queries.homework_options(user)
    if not options:
        await message.answer(
            gettext("Пришлите фото, файл или текст — всё уйдёт репетитору.")
        )
        return

    rows = [
        [InlineKeyboardButton(text=label, callback_data=f"send:{pk}")]
        for pk, label in options[:CHOICE_LIMIT]
    ]
    rows.append(
        [InlineKeyboardButton(text=gettext("Просто вопрос"), callback_data="send:none")]
    )
    await message.answer(
        gettext("Это работа по домашке или вопрос?"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("send:"))
async def pick(callback, state):
    """Запомнить выбор до следующего сообщения."""
    value = callbacks.tail(callback.data)
    if value == "none":
        homework_id = None
    else:
        # Номер домашки приходит из кнопки, а прислать можно что угодно.
        # Чужую всё равно не возьмут — выборка сужена по владельцу, — но
        # «не число» уронило бы хендлер прямо здесь.
        homework_id = callbacks.number(callback.data)
        if homework_id is None:
            await callback.answer()
            await callback.message.answer(texts.bad_button())
            return

    await state.set_state(Sending.waiting)
    await state.update_data(homework_id=homework_id)
    answer = (
        gettext("Пришлите фото, файл или текст — всё уйдёт репетитору.")
        if homework_id is None
        else gettext("Пришлите работу — прикреплю к этой домашке.")
    )

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(answer)
    await callback.answer()


@router.message(Sending.waiting)
@router.message(MEDIA)
async def receive(message, user, state, album, bot):
    """Сообщение в ленту: либо ученик сам нажал «отправить», либо прислал файл.

    Всё остальное сюда не попадает и достаётся общему хендлеру, который
    переспрашивает: случайная фраза не должна молча уйти репетитору.
    """
    downloaded = await attachments.download(bot, album)
    text = attachments.texts_of(album)
    if not text and not downloaded.files:
        # Отправлять нечего. Причину называем: «пришлите ещё раз» и «файл
        # слишком тяжёлый» — это разные советы.
        if downloaded.failed:
            answer = texts.files_failed(downloaded.failed)
        elif downloaded.too_big:
            answer = texts.files_too_big(downloaded.too_big)
        else:
            answer = gettext(
                "Принимаю текст, фотографии и файлы jpg, png, heic и pdf. "
                "Видео и голосовые — увы, нет."
            )
        await message.answer(answer)
        return

    data = await state.get_data()
    try:
        posted = await queries.post_to_thread(
            user, text=text, files=downloaded.files, homework_id=data.get("homework_id")
        )
    except ValidationError as error:
        # Правила у бота и у сайта одни: и текст ошибки берём тот же.
        await message.answer("\n".join(str(item) for item in error.messages))
        return

    # Отправили — и ждать от человека больше нечего. Следующая фраза снова
    # будет вопросом «что с этим делать?», а не молча уедет репетитору.
    await state.clear()

    lines = [gettext("Отправлено репетитору.")]
    if posted.files:
        lines.append(texts.files_added(posted.files))
    if posted.homework_label:
        lines.append(posted.homework_label)
    if downloaded.has_unsupported:
        lines.append(gettext("Видео и голосовые я принять не могу — их пропустил."))
    if downloaded.too_big:
        lines.append(texts.files_too_big(downloaded.too_big))
    if downloaded.failed:
        lines.append(texts.files_failed(downloaded.failed))
    await message.answer("\n".join(lines))
