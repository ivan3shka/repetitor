"""Мелкие помощники, чтобы тесты не повторяли одно и то же."""

from datetime import time, timedelta

from django.utils import timezone

from core.choices import (
    AvailabilityMode,
    Duration,
    ExceptionType,
    Mode,
    RequestKind,
    RequestStatus,
    Role,
    Weekday,
)
from core.models import (
    Availability,
    AvailabilityException,
    Lesson,
    LessonSeries,
    RescheduleRequest,
    StudentProfile,
    User,
)

PASSWORD = "test-pass-12345"


def make_tutor(email="tutor@test.local", **kwargs):
    return User.objects.create_user(
        email=email,
        password=PASSWORD,
        full_name=kwargs.pop("full_name", "Алексей Демидов"),
        role=Role.TUTOR,
        **kwargs,
    )


def make_student(email="student@test.local", with_profile=True, **kwargs):
    student = User.objects.create_user(
        email=email,
        password=PASSWORD,
        full_name=kwargs.pop("full_name", "Анна Соколова"),
        role=Role.STUDENT,
        **kwargs,
    )
    if with_profile:
        StudentProfile.objects.create(user=student)
    return student


def make_series(student, **kwargs):
    return LessonSeries.objects.create(
        student=student,
        weekday=kwargs.pop("weekday", Weekday.TUESDAY),
        time_local=kwargs.pop("time_local", timezone.now().time().replace(microsecond=0)),
        duration_minutes=kwargs.pop("duration_minutes", Duration.SHORT),
        mode=kwargs.pop("mode", Mode.ONLINE),
        active_from=kwargs.pop("active_from", timezone.now().date()),
        **kwargs,
    )


def make_lesson(student, **kwargs):
    return Lesson.objects.create(
        student=student,
        starts_at_utc=kwargs.pop("starts_at_utc", timezone.now() + timedelta(days=3)),
        **kwargs,
    )


def make_availability(**kwargs):
    """Окно доступности репетитора. Время — в его поясе, не в поясе ученика."""
    return Availability.objects.create(
        weekday=kwargs.pop("weekday", Weekday.TUESDAY),
        time_from=kwargs.pop("time_from", time(10, 0)),
        time_to=kwargs.pop("time_to", time(12, 0)),
        mode=kwargs.pop("mode", AvailabilityMode.ANY),
        **kwargs,
    )


def make_exception(day, **kwargs):
    """Исключение в доступности на конкретную дату."""
    return AvailabilityException.objects.create(
        date=day,
        type=kwargs.pop("type", ExceptionType.CLOSED),
        mode=kwargs.pop("mode", AvailabilityMode.ANY),
        **kwargs,
    )


def make_hold(lesson, requested_starts_at_utc, **kwargs):
    """Запрос на перенос, удерживающий слот."""
    return RescheduleRequest.objects.create(
        lesson=lesson,
        kind=RequestKind.MOVE,
        requested_starts_at_utc=requested_starts_at_utc,
        status=kwargs.pop("status", RequestStatus.PENDING),
        hold_until=kwargs.pop("hold_until", timezone.now() + timedelta(hours=48)),
        **kwargs,
    )
