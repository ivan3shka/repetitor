from django.core.management import call_command
from django.utils import timezone

from core.choices import Role
from core.models import Homework, Lesson, Review, SiteSettings, User
from core.tests.base import TestCase


class SeedDemoTests(TestCase):
    def test_command_fills_the_database(self):
        call_command("seed_demo", verbosity=0)

        self.assertEqual(User.objects.filter(role=Role.TUTOR).count(), 1)
        self.assertEqual(User.objects.filter(role=Role.STUDENT).count(), 3)
        self.assertGreaterEqual(Homework.objects.count(), 2)
        self.assertGreaterEqual(Review.objects.count(), 2)
        self.assertTrue(SiteSettings.load().hero_title_ru)

        # Уроки есть и в прошлом, и в будущем — расписание видно с обеих сторон.
        now = timezone.now()
        self.assertTrue(Lesson.objects.filter(starts_at_utc__gt=now).exists())
        self.assertTrue(Lesson.objects.filter(starts_at_utc__lt=now).exists())

        for student in User.objects.filter(role=Role.STUDENT):
            self.assertTrue(hasattr(student, "student_profile"))
            self.assertTrue(hasattr(student, "thread"))
            self.assertTrue(student.lessons.exists())

    def test_command_is_idempotent(self):
        call_command("seed_demo", verbosity=0)
        counts = (User.objects.count(), Lesson.objects.count(), Review.objects.count())

        call_command("seed_demo", verbosity=0)
        self.assertEqual(
            (User.objects.count(), Lesson.objects.count(), Review.objects.count()),
            counts,
        )
