from datetime import timedelta

from django.contrib.auth import authenticate, get_user_model
from django.db.utils import IntegrityError
from django.utils import timezone

from core.choices import Role
from core.models import StudentProfile, TelegramLinkCode
from core.tests.base import TestCase
from core.tests.factories import PASSWORD, make_student, make_tutor

User = get_user_model()


class UserModelTests(TestCase):
    def test_user_is_created_with_email_as_login(self):
        user = make_tutor()
        self.assertEqual(User.USERNAME_FIELD, "email")
        self.assertEqual(user.role, Role.TUTOR)
        self.assertTrue(user.check_password(PASSWORD))

    def test_authenticate_by_email(self):
        make_student(email="anna@test.local")
        user = authenticate(username="anna@test.local", password=PASSWORD)
        self.assertIsNotNone(user)

    def test_email_is_unique(self):
        make_student(email="same@test.local")
        with self.assertRaises(IntegrityError):
            make_student(email="same@test.local")

    def test_superuser_gets_tutor_role(self):
        admin = User.objects.create_superuser(
            email="admin@test.local", password=PASSWORD, full_name="Админ"
        )
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertEqual(admin.role, Role.TUTOR)

    def test_str_shows_name_and_email(self):
        user = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.assertEqual(str(user), "Анна Соколова (anna@test.local)")


class StudentProfileTests(TestCase):
    def test_profile_is_reachable_from_user(self):
        student = make_student()
        self.assertIsInstance(student.student_profile, StudentProfile)
        self.assertEqual(student.student_profile.lessons_done_count, 0)

    def test_profile_dies_with_user(self):
        student = make_student()
        student.delete()
        self.assertEqual(StudentProfile.objects.count(), 0)


class TelegramLinkCodeTests(TestCase):
    def test_fresh_code_is_valid(self):
        code = TelegramLinkCode.objects.create(
            user=make_student(),
            code="ABC123",
            expires_at=timezone.now() + timedelta(minutes=15),
        )
        self.assertTrue(code.is_valid())

    def test_expired_and_used_codes_are_not_valid(self):
        student = make_student()
        expired = TelegramLinkCode.objects.create(
            user=student,
            code="OLD111",
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        used = TelegramLinkCode.objects.create(
            user=student,
            code="USED22",
            expires_at=timezone.now() + timedelta(minutes=15),
            used_at=timezone.now(),
        )
        self.assertFalse(expired.is_valid())
        self.assertFalse(used.is_valid())
