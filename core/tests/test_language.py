"""Переключатель языка. Один на весь сайт: §12 ТЗ."""

from django.conf import settings
from django.urls import reverse

from core import services
from core.tests.base import TestCase
from core.tests.factories import PASSWORD, make_student

SWITCHER_MARKER = 'name="language" value="es"'


class SwitcherIsEverywhereTests(TestCase):
    """Один и тот же элемент на лендинге, на входе и в кабинете."""

    def test_landing_has_it(self):
        self.assertContains(self.client.get(reverse("index")), SWITCHER_MARKER)

    def test_login_page_has_it(self):
        self.assertContains(self.client.get(reverse("login")), SWITCHER_MARKER)

    def test_cabinet_has_it(self):
        self.client.force_login(make_student())
        self.assertContains(self.client.get(reverse("cabinet")), SWITCHER_MARKER)

    def test_profile_has_it(self):
        self.client.force_login(make_student())
        self.assertContains(self.client.get(reverse("profile")), SWITCHER_MARKER)


class AnonymousSwitchTests(TestCase):
    def test_switch_redirects_to_the_same_page_in_another_language(self):
        response = self.client.post(
            reverse("set_language"), {"language": "es", "next": "/ru/privacy/"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/es/privacy/")

    def test_choice_is_remembered_in_the_cookie(self):
        response = self.client.post(
            reverse("set_language"), {"language": "es", "next": "/ru/"}
        )
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "es")

    def test_unknown_language_changes_nothing(self):
        response = self.client.post(
            reverse("set_language"), {"language": "de", "next": "/ru/"}
        )
        self.assertEqual(response["Location"], "/ru/")
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)

    def test_switching_needs_post(self):
        self.assertEqual(self.client.get(reverse("set_language")).status_code, 405)

    def test_cannot_be_used_as_a_redirect_to_a_foreign_site(self):
        response = self.client.post(
            reverse("set_language"),
            {"language": "es", "next": "https://zloy-sayt.example/"},
        )
        self.assertEqual(response["Location"], "/")


class AuthenticatedSwitchTests(TestCase):
    """У авторизованного выбор языка — это настройка профиля."""

    def setUp(self):
        super().setUp()
        self.student = make_student(email="anna@test.local")
        self.client.force_login(self.student)

    def _switch(self, language="es", next_url=None):
        return self.client.post(
            reverse("set_language"),
            {"language": language, "next": next_url or reverse("cabinet")},
        )

    def test_choice_goes_into_the_profile(self):
        self._switch("es")
        self.student.refresh_from_db()
        self.assertEqual(self.student.language, "es")

    def test_choice_survives_a_new_browser(self):
        """Кука — не хранилище: язык должен пережить чистый браузер."""
        self._switch("es")
        # Чистый клиент: ни куки языка, ни сессии — только то, что в профиле.
        fresh_client = self.__class__.client_class()
        response = fresh_client.post(
            reverse("login"), {"username": "anna@test.local", "password": PASSWORD}
        )
        self.assertTrue(response["Location"].startswith("/es/"), response["Location"])

    def test_unknown_language_does_not_touch_the_profile(self):
        self._switch("de")
        self.student.refresh_from_db()
        self.assertEqual(self.student.language, "ru")

    def test_switch_works_while_password_change_is_pending(self):
        """Иначе испаноязычный ученик не прочитает форму, которая его держит."""
        services.issue_password(self.student)
        self.client.force_login(self.student)
        self._switch("es", next_url=reverse("password_change"))
        self.student.refresh_from_db()
        self.assertEqual(self.student.language, "es")

    def test_profile_page_switch_returns_to_the_profile(self):
        response = self._switch("es", next_url=reverse("profile"))
        self.assertEqual(response["Location"], "/es/cabinet/profile/")


class OneWriterTests(TestCase):
    """User.language меняется только через services.set_language."""

    def test_service_ignores_unsupported_language(self):
        student = make_student()
        self.assertFalse(services.set_language(student, "de"))
        student.refresh_from_db()
        self.assertEqual(student.language, "ru")

    def test_service_saves_supported_language(self):
        student = make_student()
        self.assertTrue(services.set_language(student, "es"))
        student.refresh_from_db()
        self.assertEqual(student.language, "es")

    def test_profile_form_does_not_touch_language(self):
        from core.forms import ProfileForm

        self.assertNotIn("language", ProfileForm().fields)
