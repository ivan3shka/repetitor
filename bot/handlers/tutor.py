"""Репетитор в том же боте: меню и ответ ученику реплаем. §9 ТЗ."""

from aiogram import F, Router
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from bot import attachments, menu, queries, texts
from bot.albums import AlbumMiddleware
from bot.filters import IsTutor, Linked, MenuButton

router = Router(name="tutor")
router.message.filter(Linked(), IsTutor)
router.message.middleware(AlbumMiddleware())


@router.message(F.reply_to_message)
async def reply(message, user, album, bot):
    """Реплай на сообщение о письме ученика — это ответ в его ленту.

    Кому отвечаем, понятно по пометке «#42» в начале того сообщения: бот сам её
    туда и поставил. Рядом бывает вторая, «#дз17», — тогда ответ идёт в эту
    домашку и ученик получит «домашка проверена», а не «ответ в ленте» (§10 ТЗ).
    Ленту ищем по id, а сам ответ кладёт services — та же функция, что и
    в админке.
    """
    student_id = texts.student_id_from(message.reply_to_message)
    homework_id = texts.homework_id_from(message.reply_to_message)
    if student_id is None:
        await message.answer(
            gettext(
                "Не понял, кому это. Отвечайте на сообщение, которое начинается "
                "с пометки вида «#42», — их присылаю я, когда ученик пишет. "
                "Если сообщение старое, откройте «Непрочитанные» или чат в кабинете."
            )
        )
        return

    downloaded = await attachments.download(bot, album)
    text = attachments.texts_of(album)
    if not text and not downloaded.files:
        if downloaded.failed:
            answer = texts.files_failed(downloaded.failed)
        elif downloaded.too_big:
            answer = texts.files_too_big(downloaded.too_big)
        else:
            answer = gettext("Пустой ответ отправлять не буду.")
        await message.answer(answer)
        return

    try:
        student = await queries.reply_to_student(
            user,
            student_id,
            text=text,
            files=downloaded.files,
            homework_id=homework_id,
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
    if downloaded.too_big:
        lines.append(texts.files_too_big(downloaded.too_big))
    if downloaded.failed:
        lines.append(texts.files_failed(downloaded.failed))
    await message.answer("\n".join(lines))


@router.message(MenuButton(menu.UNREAD))
async def unread(message, state):
    """Кто ждёт ответа. Каждая лента — отдельным сообщением, чтобы на неё
    можно было ответить прямо здесь."""
    await state.clear()
    cards = await queries.unread_cards()
    if not cards:
        await message.answer(texts.no_unread())
        return

    await message.answer(
        gettext("Ждут ответа: %(count)d") % {"count": len(cards)}
    )
    for card in cards:
        await message.answer(card)


@router.message(MenuButton(menu.TODAY))
async def today(message, state):
    await state.clear()
    await message.answer(await queries.tutor_schedule_text())


@router.message(MenuButton(menu.STUDENTS))
async def students(message, state):
    await state.clear()
    await message.answer(await queries.students_text())
