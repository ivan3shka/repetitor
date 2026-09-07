"""Отправить работу или вопрос. Всё уходит в ту же ленту, что и на сайте. §9 ТЗ."""

from aiogram import F, Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from bot import attachments, menu, notify, queries, texts
from bot.albums import AlbumMiddleware
from bot.filters import IsStudent, Linked, MenuButton

router = Router(name="feedback")
router.message.filter(Linked(), IsStudent)
router.callback_query.filter(Linked(), IsStudent)
# Альбом из нескольких фото придёт в хендлер одной пачкой (§15 ТЗ).
router.message.middleware(AlbumMiddleware())

# Сколько домашек предлагаем в кнопках. Больше — и список не помещается.
CHOICE_LIMIT = 5


@router.message(MenuButton(menu.SEND))
async def ask(message, user, state):
    """Спросить, к чему отнести отправку: к домашке или это просто вопрос."""
    await state.clear()
    options = await queries.homework_options(user)
    if not options:
        await message.answer(
            gettext("Пришлите фото, файл или текст — всё уйдёт репетитору в ленту.")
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
    value = callback.data.split(":", 1)[1]
    if value == "none":
        await state.update_data(homework_id=None)
        answer = gettext("Пришлите фото, файл или текст — всё уйдёт репетитору.")
    else:
        await state.update_data(homework_id=int(value))
        answer = gettext("Пришлите работу — прикреплю к этой домашке.")

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(answer)
    await callback.answer()


@router.message()
async def receive(message, user, state, album, bot):
    """Всё, что не разобрали раньше, — сообщение в ленту."""
    if (message.text or "").startswith("/"):
        await message.answer(gettext("Такой команды нет. Пользуйтесь кнопками внизу."))
        return

    downloaded = await attachments.download(bot, album)
    text = attachments.texts_of(album)
    if not text and not downloaded.files:
        await message.answer(
            gettext(
                "Принимаю текст, фотографии и файлы jpg, png, heic и pdf. "
                "Видео и голосовые — увы, нет."
            )
        )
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

    # Привязка к домашке действует на одну отправку — дальше это снова
    # обычный вопрос, иначе к домашке прилипнет вся будущая переписка.
    await state.update_data(homework_id=None)

    lines = [gettext("Отправлено репетитору.")]
    if posted.files:
        lines.append(texts.files_added(posted.files))
    if posted.homework_label:
        lines.append(posted.homework_label)
    if downloaded.has_unsupported:
        lines.append(gettext("Видео и голосовые я принять не могу — их пропустил."))
    await message.answer("\n".join(lines))

    await notify.tutor_about_message(bot, user, text=text, files=posted.files)
