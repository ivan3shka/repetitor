"""Отправить работу или вопрос. Всё уходит в ту же ленту, что и на сайте. §9 ТЗ."""

import asyncio
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from bot import attachments, callbacks, drafts, menu, queries, texts
from bot.albums import AlbumMiddleware
from bot.db import release as release_connections
from bot.filters import IsStudent, Linked, MenuButton
from core.locale import user_context

logger = logging.getLogger(__name__)

router = Router(name="feedback")
router.message.filter(Linked(), IsStudent)
router.callback_query.filter(Linked(), IsStudent)
# Альбом из нескольких фото придёт в хендлер одной пачкой (§15 ТЗ).
router.message.middleware(AlbumMiddleware())

# Сколько домашек предлагаем в кнопках. Больше — и список не помещается.
CHOICE_LIMIT = 5

# Кнопка под накопленным черновиком. Префикс свой: «send:» занят выбором
# домашки, и «send:now» перехватил бы хендлер pick, он зарегистрирован выше.
SEND_NOW = "draft:send"

# Вложение любого вида. Файл и фотография уходят в ленту всегда: с ними
# понятно, что человек прислал работу. Остальное не примем, но скажем об этом.
MEDIA = F.photo | F.document | F.video | F.voice | F.audio | F.video_note | F.animation


# Сколько пачек с файлами разбираем сразу. Файлы лежат в памяти целиком, а их
# обработка занимает ту же очередь, что и ответы остальным.
UPLOADS_AT_ONCE = asyncio.Semaphore(2)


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
    """Присланное копится в черновике, а в ленту уходит одним сообщением.

    Сюда попадает либо то, что ученик прислал после «Отправить работу», либо
    просто файл: случайная фраза уходит общему хендлеру, который переспросит.

    Ничего не отправляем сразу: страниц у работы бывает несколько, и каждая
    отдельным сообщением в ленте — это не одна работа, а пять. Ждём кнопку
    «Отправить», а если её не нажали — отправляем сами (bot/drafts.py).
    """
    sizes = attachments.sizes_of(album)
    if not sizes:
        await _collect(message, user, state, album, bot)
        return
    try:
        # До скачивания: иначе лишние файлы успели бы занять память.
        await queries.reserve_uploads(user, sizes)
    except ValidationError as error:
        await message.answer("\n".join(str(item) for item in error.messages))
        return
    async with UPLOADS_AT_ONCE:
        await _collect(message, user, state, album, bot)


async def _collect(message, user, state, album, bot):
    """Скачать, положить в черновик и рассказать, что получилось."""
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

    # Домашку выбирают один раз, кнопкой, до первого файла; дальше она лежит
    # в состоянии и достаётся каждому следующему сообщению той же работы.
    data = await state.get_data()
    draft = await queries.add_to_draft(
        user,
        text=text,
        files=downloaded.files,
        homework_id=data.get("homework_id"),
    )

    problems = list(draft.refused)
    if draft.dropped:
        problems.append(texts.files_over_limit(draft.dropped))
    if downloaded.has_unsupported:
        problems.append(gettext("Видео и голосовые я принять не могу — их пропустил."))
    if downloaded.too_big:
        problems.append(texts.files_too_big(downloaded.too_big))
    if downloaded.failed:
        problems.append(texts.files_failed(downloaded.failed))

    if draft.is_empty:
        # Был только файл, и он не подошёл. Отправлять пока нечего.
        await message.answer("\n".join(problems))
        return

    lines = [
        gettext("Принял. Добавьте ещё или нажмите «Отправить»."),
        texts.draft_collected(draft),
        *problems,
    ]
    await message.answer("\n".join(lines), reply_markup=_send_keyboard())
    # Отсчёт идёт от последнего сообщения: пока человек досылает страницы,
    # автоотправка каждый раз отодвигается.
    drafts.arm(user.pk, _autosend(bot, user, state))


def _send_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=gettext("Отправить"), callback_data=SEND_NOW)]
        ]
    )


@router.callback_query(F.data == SEND_NOW)
async def send_now(callback, user, state, bot):
    """Кнопка «Отправить»: накопленное уходит в ленту прямо сейчас."""
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer()
    drafts.disarm(user.pk)
    if not await _post(bot, user, state, callback.message.answer):
        # Черновик уже забрал таймер — секунда разницы. Второй раз то же
        # самое отправлять не станем, но и промолчать нельзя.
        await callback.message.answer(gettext("Уже отправлено."))


async def resume_drafts(bot):
    """Бот перезапустился: завести таймеры для того, что осталось в базе.

    Ждём обычные две минуты, а не шлём сразу: ученик мог быть посреди съёмки.
    """
    for student in await queries.students_with_drafts():
        drafts.arm(student.pk, _autosend(bot, student))


def _autosend(bot, user, state=None):
    """Корутинная функция для таймера: отправить накопленное само.

    Работает уже вне апдейта, поэтому язык и пояс человека включаем руками:
    UserMiddleware сюда не достаёт (см. core/locale.py). База — тоже своя
    забота: мидлварь, которая отдаёт отработавшие соединения, осталась снаружи.
    """

    async def answer(text, **kwargs):
        # Отвязал бота, пока черновик ждал, — работа уйдёт, ответить некуда.
        if user.telegram_id is None:
            return
        try:
            await bot.send_message(user.telegram_id, text, **kwargs)
        except TelegramAPIError as error:
            # Работа уже в ленте. Не дошло только подтверждение.
            logger.warning("Не дошёл ответ об автоотправке: %s", error)

    async def send():
        await release_connections()
        try:
            with user_context(user):
                await _post(bot, user, state, answer, auto=True)
        finally:
            # Соединение, на котором работала задача, не должно достаться
            # следующему мёртвым — ровно то же делает DatabaseMiddleware.
            await release_connections()

    return send


async def _post(bot, user, state, answer, auto=False):
    """Отправить черновик и отчитаться. False — отправлять было нечего."""
    try:
        posted = await queries.send_draft(user)
    except ValidationError as error:
        # Отказ один — слишком много сообщений подряд. Черновик остался в базе:
        # уйдёт сам чуть позже или по кнопке.
        lines = [str(item) for item in error.messages]
        lines.append(gettext("Присланное сохранил, отправлю сам через 15 минут."))
        await answer("\n".join(lines), reply_markup=_send_keyboard())
        drafts.arm(user.pk, _autosend(bot, user, state), drafts.RETRY_DELAY)
        return True
    if posted is None:
        return False

    # Отправили — и ждать от человека больше нечего. Следующая фраза снова
    # будет вопросом «что с этим делать?», а не молча уедет репетитору.
    if state is not None:
        await state.clear()

    lines = [
        gettext("Прошло две минуты — отправил репетитору.")
        if auto
        else gettext("Отправлено репетитору.")
    ]
    if posted.files:
        lines.append(texts.files_added(posted.files))
    if posted.homework_label:
        lines.append(posted.homework_label)
    await answer("\n".join(lines))
    return True
