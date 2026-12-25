"""Мостик между асинхронным ботом и синхронным Django.

Каждая функция — это вызов core.services, завёрнутый в sync_to_async. Своих
правил здесь нет: где в кабинете зовётся services.post_message, там же и
в боте зовётся она (§2 ТЗ).

Данные из базы дочитываются здесь же, внутри синхронного кода, — наружу
уходит либо готовая строка, либо простые значения. Отдать хендлеру ленивый
QuerySet нельзя: он сходит в базу в асинхронном контексте и упадёт.
"""

from dataclasses import dataclass
from datetime import datetime

from asgiref.sync import sync_to_async
from django.core.exceptions import ValidationError
from django.utils import timezone

from bot import texts
from core import services

# Сколько ближайших уроков показываем в чате. Дальше — в кабинете.
SCHEDULE_LIMIT = 10

link_telegram = sync_to_async(services.link_telegram)
# Токен ссылки считается по свежему паролю из базы, поэтому тоже не в цикле.
password_reset_url = sync_to_async(services.password_reset_url)


@sync_to_async
def schedule_text(student):
    """Ближайшие уроки на горизонт планирования, готовым сообщением."""
    horizon = timezone.now() + services.SCHEDULE_HORIZON
    lessons = list(services.upcoming_lessons(student, until=horizon)[:SCHEDULE_LIMIT])
    return texts.schedule(lessons)


@sync_to_async
def homework_text(student):
    """Что задано и до какого числа."""
    return texts.homework(list(services.current_homework(student)))


@sync_to_async
def homework_options(student):
    """К каким домашкам можно привязать отправку: список (id, подпись)."""
    return [
        (item.pk, texts.homework_label(item))
        for item in services.homework_choices(student)[:5]
    ]


@dataclass(frozen=True)
class Posted:
    """Что получилось положить в ленту — для подтверждения ученику."""

    files: int
    homework_label: str


@sync_to_async
def post_to_thread(student, text):
    """Положить вопрос ученика в его ленту, без файлов и домашки."""
    services.post_message(student=student, author=student, text=text)


reserve_uploads = sync_to_async(services.reserve_uploads)
add_to_draft = sync_to_async(services.add_to_draft)
students_with_drafts = sync_to_async(services.students_with_drafts)


@sync_to_async
def send_draft(student):
    """Отправить накопленное. None — черновик уже ушёл."""
    message = services.send_draft(student)
    if message is None:
        return None
    return Posted(
        files=message.attachments.count(),
        homework_label=(
            texts.homework_label(message.homework) if message.homework else ""
        ),
    )


@sync_to_async
def reply_to_student(tutor, student_id, text="", files=(), homework_id=None):
    """Ответ репетитора в ленту ученика. Возвращает ученика или None.

    Домашку ищем среди домашек этого ученика: её номер приехал из текста
    сообщения, а текст можно и подделать (§13 ТЗ). Пометки не было — обычный
    ответ в ленте, ровно как без выбора домашки в кабинете и в админке.

    Сам ответ кладёт services.reply_in_thread — та же функция, что зовут чаты
    в кабинете репетитора и страница ленты в админке. Там же гаснет счётчик
    непрочитанного: иначе лента остаётся в «Непрочитанных» навсегда.
    """
    student = services.get_student(student_id)
    if student is None:
        return None
    homework = (
        services.homework_for_student(student, homework_id) if homework_id else None
    )
    services.reply_in_thread(
        student=student, tutor=tutor, text=text, files=files, homework=homework
    )
    return student


@sync_to_async
def create_review(student, rating, text, author_role, is_anonymous):
    return services.create_review(
        student=student,
        rating=rating,
        text=text,
        author_role=author_role,
        is_anonymous=is_anonymous,
    )


# Репетитор целиком, а не только его telegram_id: уведомление ему пишется
# на его языке, и язык берётся из того же профиля.
get_tutor = sync_to_async(services.get_tutor)


# --- Что показываем репетитору ----------------------------------------------


@sync_to_async
def unread_cards():
    """Ленты, ждущие ответа: каждая — отдельным сообщением, чтобы на неё
    можно было ответить реплаем."""
    return [texts.unread_card(item) for item in services.unread_threads()]


@sync_to_async
def tutor_schedule_text():
    """Уроки репетитора на сегодня и завтра, в его поясе."""
    return texts.tutor_days(services.tutor_schedule())


@sync_to_async
def students_text():
    """Ученики и ближайший урок каждого."""
    return texts.students(
        [
            (student.full_name, services.next_lesson(student))
            for student in services.active_students()
        ]
    )


# --- Переносы и отмены. §5 и §9 ТЗ ------------------------------------------


@dataclass(frozen=True)
class LessonCard:
    """Урок в том виде, в каком его показывает и предлагает изменить бот."""

    pk: int
    label: str
    can_change: bool
    can_undo: bool = False


def _card(lesson):
    return LessonCard(
        pk=lesson.pk,
        label=texts.lesson_label(lesson),
        can_change=services.can_change_lesson(lesson),
        can_undo=services.can_undo_cancel(lesson),
    )


@sync_to_async
def changeable_lessons(student):
    """Уроки под кнопками расписания: что можно изменить и что можно вернуть."""
    horizon = timezone.now() + services.SCHEDULE_HORIZON
    lessons = list(services.upcoming_lessons(student, until=horizon)[:SCHEDULE_LIMIT])
    lessons += services.undoable_lessons(student)
    return [_card(lesson) for lesson in lessons]


@sync_to_async
def lesson_of(student, lesson_id):
    """Урок ученика по id из кнопки. Чужой не найдётся (§13 ТЗ)."""
    lesson = services.get_lesson(student, lesson_id)
    return _card(lesson) if lesson else None


@sync_to_async
def slot_options(student, lesson_id, limit):
    """Свободные слоты для переноса: список (значение, подпись)."""
    lesson = services.get_lesson(student, lesson_id)
    if lesson is None:
        return []
    slots = services.reschedule_options(lesson)[:limit]
    return [(slot.value, texts.slot_label(slot)) for slot in slots]


def _moment(slot_value):
    """Время из кнопки. None — прислали не время или время без пояса.

    Значение приезжает в callback_data, то есть от клиента. Без разбора
    fromisoformat падает на любой строке, а наивное время (без пояса) прошло
    бы дальше и уронило расчёт: в базе у нас всё в UTC (§15 ТЗ).
    """
    try:
        moment = datetime.fromisoformat(slot_value)
    except (TypeError, ValueError):
        return None
    return moment if timezone.is_aware(moment) else None


@sync_to_async
def request_move(student, lesson_id, slot_value, comment=""):
    """Запрос на перенос. Возвращает подпись нового времени.

    Занятость слота ещё раз проверяет services: между показом кнопок и
    нажатием время могли занять (§15 ТЗ).
    """
    lesson = services.get_lesson(student, lesson_id)
    if lesson is None:
        return None
    moment = _moment(slot_value)
    if moment is None:
        raise ValidationError(texts.bad_button())
    request = services.request_move(lesson, moment, comment=comment)
    return texts.moment_label(request.requested_starts_at_utc)


@sync_to_async
def cancel_lesson(student, lesson_id, comment=""):
    """Отмена урока учеником. Возвращает подпись отменённого урока.

    Причина уходит репетитору вместе с отменой — та же, что просит кабинет.
    """
    lesson = services.get_lesson(student, lesson_id)
    if lesson is None:
        return None
    services.cancel_by_student(lesson, comment=comment)
    return texts.lesson_label(lesson)


@sync_to_async
def undo_cancel(student, lesson_id):
    """Вернуть свою же отмену, пока время свободно."""
    lesson = services.get_lesson(student, lesson_id)
    if lesson is None:
        return None
    services.undo_cancel(lesson)
    return texts.lesson_label(lesson)


@sync_to_async
def resolve_reschedule(tutor, request_id, approved, comment=""):
    """Решение репетитора по запросу. Возвращает готовый ответ ему же."""
    reschedule = services.get_reschedule_request(request_id)
    if reschedule is None:
        return None
    # Ответ строим по тому, что вернул services: у него на руках свежая
    # строка, а наша копия так и осталась со старым статусом.
    resolved = services.resolve_reschedule(reschedule, approved, tutor_comment=comment)
    return texts.resolved(resolved)


@sync_to_async
def reschedule_summary(request_id):
    """Что это был за запрос — для сообщения репетитору. None — запроса нет."""
    reschedule = services.get_reschedule_request(request_id)
    return texts.reschedule_summary(reschedule) if reschedule else None
