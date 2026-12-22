from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.utils import IntegrityError
from django.utils import timezone

from core.choices import Duration, LessonStatus, RequestKind
from core.models import Lesson, RescheduleRequest
from core.tests.base import TestCase
from core.tests.factories import make_lesson, make_series, make_student


class LessonTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student()
        self.series = make_series(self.student)

    def test_lesson_links_to_student_and_series(self):
        lesson = make_lesson(
            self.student, series=self.series, series_date=timezone.now().date()
        )
        self.assertEqual(lesson.status, LessonStatus.PLANNED)
        self.assertIn(lesson, self.student.lessons.all())
        self.assertIn(lesson, self.series.lessons.all())

    def test_ends_at_utc_adds_duration(self):
        start = timezone.now() + timedelta(days=1)
        lesson = make_lesson(
            self.student, starts_at_utc=start, duration_minutes=Duration.LONG
        )
        self.assertEqual(lesson.ends_at_utc, start + timedelta(minutes=90))

    def test_second_lesson_with_same_series_and_date_is_rejected(self):
        """Ночная генерация не должна создавать урок дважды на одну дату."""
        day = timezone.now().date() + timedelta(days=7)
        make_lesson(self.student, series=self.series, series_date=day)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_lesson(
                    self.student,
                    series=self.series,
                    series_date=day,
                    starts_at_utc=timezone.now() + timedelta(days=8),
                )

        self.assertEqual(Lesson.objects.filter(series=self.series).count(), 1)

    def test_one_off_lessons_are_not_limited_by_the_constraint(self):
        """У разовых уроков series = null, а NULL в Postgres друг другу не равны."""
        day = timezone.now().date() + timedelta(days=7)
        make_lesson(self.student, series=None, series_date=day)
        make_lesson(self.student, series=None, series_date=day)
        self.assertEqual(Lesson.objects.filter(series__isnull=True).count(), 2)

    def test_naive_datetime_is_rejected(self):
        """Время без пояса в базу не пускаем: в базе всё в UTC."""
        naive = datetime(2026, 10, 1, 17, 0)
        with self.assertRaises(ValueError) as caught:
            make_lesson(self.student, starts_at_utc=naive)
        self.assertIn("часовым поясом", str(caught.exception))
        self.assertEqual(Lesson.objects.count(), 0)

    def test_aware_datetime_is_stored_as_utc(self):
        """17:00 в Москве — это 14:00 UTC, в базе лежит именно UTC."""
        moscow = datetime(2026, 10, 1, 17, 0, tzinfo=ZoneInfo("Europe/Moscow"))
        lesson = make_lesson(self.student, starts_at_utc=moscow)
        lesson.refresh_from_db()
        self.assertEqual(lesson.starts_at_utc.astimezone(ZoneInfo("UTC")).hour, 14)


class RescheduleRequestTests(TestCase):
    def test_request_links_to_lesson(self):
        student = make_student()
        lesson = make_lesson(student)
        request = RescheduleRequest.objects.create(
            lesson=lesson,
            kind=RequestKind.MOVE,
            requested_starts_at_utc=timezone.now() + timedelta(days=5),
            hold_until=timezone.now() + timedelta(hours=48),
        )
        self.assertIn(request, lesson.reschedule_requests.all())

    def test_cancel_request_has_no_new_time(self):
        student = make_student()
        request = RescheduleRequest.objects.create(
            lesson=make_lesson(student), kind=RequestKind.CANCEL
        )
        self.assertIsNone(request.requested_starts_at_utc)

    def test_naive_hold_until_is_rejected(self):
        student = make_student()
        with self.assertRaises(ValueError):
            RescheduleRequest.objects.create(
                lesson=make_lesson(student),
                kind=RequestKind.MOVE,
                hold_until=datetime(2026, 10, 1, 12, 0),
            )
