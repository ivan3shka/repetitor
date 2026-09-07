"""Мелкие помощники, чтобы тесты не повторяли одно и то же."""

from datetime import timedelta

from django.utils import timezone

from core.choices import Duration, Mode, Role, Weekday
from core.models import Lesson, LessonSeries, StudentProfile, User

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
