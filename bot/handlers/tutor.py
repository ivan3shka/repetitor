"""Репетитор в том же боте: ответ ученику реплаем прямо в чате. §9 ТЗ."""

from aiogram import F, Router
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from bot import attachments, notify, queries, texts
from bot.albums import AlbumMiddleware
from bot.filters import IsTutor, Linked

router = Router(name="tutor")
router.message.filter(Linked(), IsTutor, F.reply_to_message)
router.message.middleware(AlbumMiddleware())


@router.message()
async def reply(message, user, album, bot):
    """Реплай на сообщение о письме ученика — это ответ в его ленту.

    Кому отвечаем, понятно по пометке «#42» в том сообщении: бот сам её туда
    и поставил. Ленту ищем по этому id, а сам ответ кладёт services — та же
    функция, что и в админке.
    """
    student_id = notify.student_id_from(message.reply_to_message)
    if student_id is None:
        await message.answer(
            gettext("Ответьте реплаем на сообщение о письме ученика — тогда я пойму, "
                    "кому писать.")
        )
        return

    downloaded = await attachments.download(bot, album)
    text = attachments.texts_of(album)
    if not text and not downloaded.files:
        await message.answer(gettext("Пустой ответ отправлять не буду."))
        return

    try:
        student = await queries.reply_to_student(
            user, student_id, text=text, files=downloaded.files
        )
    except ValidationError as error:
        await message.answer("\n".join(str(item) for item in error.messages))
        return

    if student is None:
        await message.answer(gettext("Не нашёл такого ученика."))
        return

    lines = [gettext("Отправлено ученику %(name)s.") % {"name": student.full_name}]
    if downloaded.files:
        lines.append(texts.files_added(len(downloaded.files)))
    await message.answer("\n".join(lines))

    await notify.student_about_reply(
        bot, student, text=text, files=len(downloaded.files)
    )
