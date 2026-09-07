"""Мостик между асинхронным ботом и синхронным Django.

Каждая функция — это вызов core.services, завёрнутый в sync_to_async. Своих
правил здесь нет: где в кабинете зовётся services.post_message, там же и
в боте зовётся она (§2 ТЗ).

Данные из базы дочитываются здесь же, внутри синхронного кода, — наружу
уходит либо готовая строка, либо простые значения. Отдать хендлеру ленивый
QuerySet нельзя: он сходит в базу в асинхронном контексте и упадёт.
"""

from dataclasses import dataclass

from asgiref.sync import sync_to_async
from django.utils import timezone

from bot import texts
from core import services

# Сколько ближайших уроков показываем в чате. Дальше — в кабинете.
SCHEDULE_LIMIT = 10

get_user = sync_to_async(services.user_by_telegram_id)
link_telegram = sync_to_async(services.link_telegram)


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
def post_to_thread(student, text="", files=(), homework_id=None):
    """Положить сообщение ученика в его ленту.

    Домашку ищем среди домашек этого ученика: id пришёл из кнопки, а кнопку
    можно нажать и чужую — выборка всегда сужена по владельцу (§13 ТЗ).
    """
    homework = (
        services.homework_for_student(student, homework_id) if homework_id else None
    )
    services.post_message(
        student=student,
        author=student,
        text=text,
        files=files,
        homework=homework,
        # То же правило, что и в кабинете: файл к домашке — это сдача работы.
        is_submission=bool(homework and files),
    )
    return Posted(
        files=len(files),
        homework_label=texts.homework_label(homework) if homework else "",
    )


@sync_to_async
def reply_to_student(tutor, student_id, text="", files=()):
    """Ответ репетитора в ленту ученика. Возвращает ученика или None."""
    student = services.get_student(student_id)
    if student is None:
        return None
    services.post_message(student=student, author=tutor, text=text, files=files)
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
