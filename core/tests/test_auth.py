"""Вход, выход, смена пароля и принудительная смена. §13 ТЗ."""

from django.contrib.auth import get_user_model
from django.urls import reverse

from core import services
from core.tests.base import TestCase
from core.tests.factories import PASSWORD, make_student, make_tutor

User = get_user_model()

NEW_PASSWORD = "sovsem-drugoi-parol-42"


class LoginTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student(email="anna@test.local")

    def test_login_page_opens(self):
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)

    def test_login_by_email_and_password(self):
        response = self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": PASSWORD},
        )
        self.assertRedirects(response, reverse("cabinet"))
        self.assertEqual(self.client.session["_auth_user_id"], str(self.student.pk))

    def test_wrong_password_does_not_let_in(self):
        response = self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": "не тот пароль"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_archived_student_cannot_log_in(self):
        """Архив вместо удаления, но вход архивному закрыт."""
        self.student.is_archived = True
        self.student.save()
        self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": PASSWORD},
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_switches_interface_to_user_language(self):
        self.student.language = "es"
        self.student.save()
        response = self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": PASSWORD},
        )
        self.assertTrue(response["Location"].startswith("/es/"))

    def test_logout_needs_post(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_ends_session(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("index"))
        self.assertNotIn("_auth_user_id", self.client.session)


class PasswordChangeTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student(email="anna@test.local")
        self.client.force_login(self.student)

    def test_password_really_changes(self):
        response = self.client.post(
            reverse("password_change"),
            {
                "old_password": PASSWORD,
                "new_password1": NEW_PASSWORD,
                "new_password2": NEW_PASSWORD,
            },
        )
        self.assertRedirects(response, reverse("cabinet"))
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(NEW_PASSWORD))

    def test_short_password_is_rejected(self):
        """§13 ТЗ: не меньше 8 символов."""
        response = self.client.post(
            reverse("password_change"),
            {"old_password": PASSWORD, "new_password1": "korot1", "new_password2": "korot1"},
        )
        self.assertEqual(response.status_code, 200)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(PASSWORD))


class MustChangePasswordTests(TestCase):
    """Флаг стоит — кабинет закрыт, пока пароль не сменён."""

    def setUp(self):
        super().setUp()
        self.student = make_student(email="anna@test.local")
        self.issued = services.issue_password(self.student)
        self.student.refresh_from_db()

    def test_issue_password_raises_the_flag(self):
        self.assertTrue(self.student.must_change_password)
        self.assertTrue(self.student.check_password(self.issued))

    def test_cabinet_redirects_to_password_change(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("cabinet"))
        self.assertRedirects(response, reverse("password_change"))

    def test_profile_redirects_too(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("profile"))
        self.assertRedirects(response, reverse("password_change"))

    def test_landing_redirects_too(self):
        """Редиректим отовсюду: недосменённый пароль знает не только ученик."""
        self.client.force_login(self.student)
        response = self.client.get(reverse("index"))
        self.assertRedirects(response, reverse("password_change"))

    def test_password_change_page_itself_opens(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("password_change")).status_code, 200)

    def test_logout_is_allowed_with_the_flag(self):
        """Иначе с чужого компьютера не выйти, не сменив пароль."""
        self.client.force_login(self.student)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("index"))

    def test_flag_drops_after_change_and_cabinet_opens(self):
        self.client.force_login(self.student)
        self.client.post(
            reverse("password_change"),
            {
                "old_password": self.issued,
                "new_password1": NEW_PASSWORD,
                "new_password2": NEW_PASSWORD,
            },
        )
        self.student.refresh_from_db()
        self.assertFalse(self.student.must_change_password)
        self.assertEqual(self.client.get(reverse("cabinet")).status_code, 200)

    def test_flag_does_not_touch_anonymous_visitor(self):
        self.assertEqual(self.client.get(reverse("index")).status_code, 200)

    def test_tutor_with_flag_is_stopped_in_admin_too(self):
        tutor = make_tutor(is_staff=True, is_superuser=True)
        services.issue_password(tutor)
        self.client.force_login(tutor)
        response = self.client.get(reverse("admin:index"))
        self.assertRedirects(response, reverse("password_change"))


class GeneratedPasswordTests(TestCase):
    def test_generated_password_passes_our_own_validators(self):
        """Сгенерированный пароль не должен спотыкаться о правила §13."""
        from django.contrib.auth.password_validation import validate_password

        for _ in range(20):
            validate_password(services.generate_password())

    def test_two_passwords_are_different(self):
        self.assertNotEqual(services.generate_password(), services.generate_password())
