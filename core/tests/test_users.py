from datetime import timedelta

from django.contrib.auth import authenticate, get_user_model
from django.db.utils import IntegrityError
from django.utils import timezone

from core import services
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


class StudentProfileAutoCreationTests(TestCase):
    """Профиль заводится сам, а не зависит от того, заметили ли инлайн.

    До этого профиль создавался только руками в админке, а на форме создания
    ученика инлайна нет вовсе — у живых учеников профиля не оказалось, и
    ссылка на созвон с форматом занятий брать было неоткуда.
    """

    def test_profile_appears_on_plain_create_user(self):
        # Через create_user, мимо всякой админки и фабрики с профилем.
        student = User.objects.create_user(
            email="fresh@test.local",
            password=PASSWORD,
            full_name="Настя",
            role=Role.STUDENT,
        )
        self.assertTrue(StudentProfile.objects.filter(user=student).exists())

    def test_tutor_does_not_get_a_student_profile(self):
        make_tutor()
        self.assertEqual(StudentProfile.objects.count(), 0)

    def test_saving_again_does_not_duplicate_or_reset_the_profile(self):
        student = make_student()
        student.student_profile.meet_link = "https://meet.test/anna"
        student.student_profile.save()

        student.full_name = "Анна Соколова-Иванова"
        student.save()

        self.assertEqual(StudentProfile.objects.filter(user=student).count(), 1)
        student.student_profile.refresh_from_db()
        self.assertEqual(student.student_profile.meet_link, "https://meet.test/anna")

    def test_profile_appears_when_a_user_becomes_a_student(self):
        user = make_tutor(email="was-tutor@test.local")
        self.assertEqual(StudentProfile.objects.count(), 0)

        user.role = Role.STUDENT
        user.save()

        self.assertTrue(StudentProfile.objects.filter(user=user).exists())

    def test_student_without_profile_is_still_usable(self):
        """Ученик из старой базы, заведённый до появления сигнала.

        Такие записи на сервере есть, и падать на них нельзя: профиль
        подтянется при первом же сохранении.
        """
        student = make_student(with_profile=False)
        self.assertFalse(StudentProfile.objects.filter(user=student).exists())

        # Ничего не роняет и чинится обычным сохранением.
        services.ensure_student_profile(student)
        self.assertTrue(StudentProfile.objects.filter(user=student).exists())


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
