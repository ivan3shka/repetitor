"""Заведение ученика в админке: пароль генерируется и виден один раз. §8 ТЗ."""

import re

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from core.choices import Role
from core.tests.base import TestCase
from core.tests.factories import make_student, make_tutor

User = get_user_model()

ADD_USER_URL = "admin:core_user_add"


class StudentCreationTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.client.force_login(self.tutor)

    def _create_student(self, email="new@test.local"):
        return self.client.post(
            reverse(ADD_USER_URL),
            {
                "email": email,
                "full_name": "Новый Ученик",
                "role": Role.STUDENT,
                "language": "ru",
                "timezone": "UTC",
            },
            follow=True,
        )

    def test_add_form_does_not_ask_for_password(self):
        response = self.client.get(reverse(ADD_USER_URL))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="password1"')

    def test_student_is_created_with_flag_and_usable_password(self):
        self._create_student()
        student = User.objects.get(email="new@test.local")
        self.assertEqual(student.role, Role.STUDENT)
        self.assertTrue(student.must_change_password)
        self.assertTrue(student.has_usable_password())

    def test_password_is_shown_once_and_actually_works(self):
        response = self._create_student()
        shown = [str(m) for m in response.context["messages"]]
        with_password = [text for text in shown if "Пароль для new@test.local" in text]
        self.assertEqual(len(with_password), 1, shown)

        match = re.search(r"Пароль для new@test\.local: (\S+)", with_password[0])
        self.assertIsNotNone(match)
        student = User.objects.get(email="new@test.local")
        self.assertTrue(student.check_password(match.group(1)))

    def test_password_is_not_shown_on_the_next_page(self):
        """«Показывается один раз» — значит на карточке ученика его уже нет."""
        self._create_student()
        student = User.objects.get(email="new@test.local")
        response = self.client.get(
            reverse("admin:core_user_change", args=[student.pk])
        )
        self.assertNotContains(response, "Пароль для new@test.local")

    def test_editing_a_student_does_not_reset_the_password(self):
        self._create_student()
        student = User.objects.get(email="new@test.local")
        old_hash = student.password
        self.client.post(
            reverse("admin:core_user_change", args=[student.pk]),
            {
                "email": student.email,
                "full_name": "Другое Имя",
                "role": Role.STUDENT,
                "language": "ru",
                "timezone": "UTC",
                "student_profile-TOTAL_FORMS": "1",
                "student_profile-INITIAL_FORMS": "0",
                "student_profile-MIN_NUM_FORMS": "0",
                "student_profile-MAX_NUM_FORMS": "1",
                "student_profile-0-school_system": "ru",
                "student_profile-0-default_mode": "online",
                "student_profile-0-lessons_done_count": "0",
            },
        )
        student.refresh_from_db()
        self.assertEqual(student.full_name, "Другое Имя")
        self.assertEqual(student.password, old_hash)


class ArchiveActionTests(TestCase):
    def test_action_archives_instead_of_deleting(self):
        tutor = make_tutor(is_staff=True, is_superuser=True)
        student = make_student(email="anna@test.local")
        self.client.force_login(tutor)
        self.client.post(
            reverse("admin:core_user_changelist"),
            {"action": "archive", "_selected_action": [str(student.pk)]},
        )
        student.refresh_from_db()
        self.assertTrue(student.is_archived)
        self.assertTrue(User.objects.filter(pk=student.pk).exists())


class CreateSuperuserCommandTests(TestCase):
    def test_createsuperuser_makes_a_tutor(self):
        """Иначе суперпользователь заводится учеником и права ведут себя странно."""
        call_command(
            "createsuperuser",
            interactive=False,
            email="admin@test.local",
            full_name="Алексей Демидов",
            verbosity=0,
        )
        admin = User.objects.get(email="admin@test.local")
        self.assertEqual(admin.role, Role.TUTOR)
        self.assertTrue(admin.is_tutor)
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)

    def test_ordinary_user_stays_a_student(self):
        User.objects.create_user(
            email="anna@test.local", password="x" * 12, full_name="Анна"
        )
        self.assertEqual(User.objects.get(email="anna@test.local").role, Role.STUDENT)
