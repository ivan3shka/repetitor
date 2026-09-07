"""Кабинет: пускаем только своих и только к своему. §13 ТЗ."""

from django.test import override_settings
from django.urls import reverse

from core.access import own_object_or_404
from core.models import Lesson
from core.tests.base import TestCase
from core.tests.factories import make_lesson, make_student

CABINET_PAGES = ["cabinet", "profile"]


class AnonymousVisitorTests(TestCase):
    def test_cabinet_pages_send_to_login(self):
        for name in CABINET_PAGES:
            with self.subTest(page=name):
                url = reverse(name)
                response = self.client.get(url)
                self.assertRedirects(response, f"{reverse('login')}?next={url}")

    def test_password_change_sends_to_login_too(self):
        url = reverse("password_change")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_timezone_endpoint_is_closed(self):
        response = self.client.post(reverse("detect_timezone"), {"timezone": "UTC"})
        self.assertEqual(response.status_code, 302)


class CabinetPagesTests(TestCase):
    def setUp(self):
        self.student = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.client.force_login(self.student)

    def test_home_greets_by_name(self):
        response = self.client.get(reverse("cabinet"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Анна")

    def test_home_does_not_show_other_students(self):
        make_student(email="boris@test.local", full_name="Борис Петров")
        response = self.client.get(reverse("cabinet"))
        self.assertNotContains(response, "Борис")
        self.assertNotContains(response, "boris@test.local")

    def test_profile_shows_own_data_only(self):
        make_student(email="boris@test.local", full_name="Борис Петров")
        response = self.client.get(reverse("profile"))
        self.assertContains(response, "Анна Соколова")
        self.assertNotContains(response, "Борис Петров")

    def test_profile_saves_name_and_timezone(self):
        response = self.client.post(
            reverse("profile"),
            {"full_name": "Анна С.", "timezone": "America/Argentina/Buenos_Aires"},
        )
        self.assertEqual(response.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.full_name, "Анна С.")
        self.assertEqual(self.student.timezone, "America/Argentina/Buenos_Aires")

    def test_profile_shows_the_same_language_switcher(self):
        """Язык на странице профиля — не второй список, а тот же переключатель."""
        response = self.client.get(reverse("profile"))
        self.assertContains(response, reverse("set_language"))
        self.assertNotContains(response, 'name="language" id="id_language"')

    def test_profile_edits_only_its_owner(self):
        """Форма профиля работает от request.user, чужой pk подсунуть некуда."""
        other = make_student(email="boris@test.local", full_name="Борис Петров")
        self.client.post(
            reverse("profile"),
            {"full_name": "Взломал", "timezone": "UTC", "pk": other.pk},
        )
        other.refresh_from_db()
        self.assertEqual(other.full_name, "Борис Петров")


class TimezoneDetectionTests(TestCase):
    def setUp(self):
        self.student = make_student()
        self.client.force_login(self.student)

    def test_browser_timezone_is_saved_once(self):
        response = self.client.post(
            reverse("detect_timezone"), {"timezone": "America/Argentina/Buenos_Aires"}
        )
        self.assertEqual(response.status_code, 204)
        self.student.refresh_from_db()
        self.assertEqual(self.student.timezone, "America/Argentina/Buenos_Aires")
        self.assertTrue(self.student.timezone_detected)

    def test_second_attempt_does_not_overwrite(self):
        """Пояс определяется при первом входе, дальше — только руками (§5 ТЗ)."""
        self.client.post(reverse("detect_timezone"), {"timezone": "Europe/Madrid"})
        self.client.post(reverse("detect_timezone"), {"timezone": "Asia/Tokyo"})
        self.student.refresh_from_db()
        self.assertEqual(self.student.timezone, "Europe/Madrid")

    def test_garbage_timezone_is_ignored(self):
        # Мусор из браузера ожидаем и логируем — assertLogs заодно убирает
        # предупреждение из вывода тестов.
        with self.assertLogs("core.services", level="WARNING"):
            self.client.post(reverse("detect_timezone"), {"timezone": "Мордор/Барад-Дур"})
        self.student.refresh_from_db()
        self.assertEqual(self.student.timezone, "UTC")
        self.assertFalse(self.student.timezone_detected)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(reverse("detect_timezone")).status_code, 405)

    def test_script_disappears_after_detection(self):
        page = self.client.get(reverse("cabinet"))
        self.assertContains(page, "resolvedOptions")
        self.client.post(reverse("detect_timezone"), {"timezone": "Europe/Madrid"})
        page = self.client.get(reverse("cabinet"))
        self.assertNotContains(page, "resolvedOptions")


@override_settings(ROOT_URLCONF="core.tests.urls_probe")
class ForeignObjectTests(TestCase):
    """Чужой объект отдаёт 404, а не 403: о его существовании не намекаем."""

    def setUp(self):
        self.anna = make_student(email="anna@test.local")
        self.boris = make_student(email="boris@test.local")
        self.anna_lesson = make_lesson(self.anna)
        self.boris_lesson = make_lesson(self.boris)
        self.client.force_login(self.anna)

    def test_own_object_opens(self):
        url = reverse("probe_lesson", args=[self.anna_lesson.pk])
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_foreign_object_gives_404_not_403(self):
        url = reverse("probe_lesson", args=[self.boris_lesson.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_missing_object_looks_exactly_the_same(self):
        missing = reverse("probe_lesson", args=[self.boris_lesson.pk + 1000])
        foreign = reverse("probe_lesson", args=[self.boris_lesson.pk])
        self.assertEqual(
            self.client.get(missing).status_code, self.client.get(foreign).status_code
        )


class OwnObjectHelperTests(TestCase):
    def setUp(self):
        self.anna = make_student(email="anna@test.local")
        self.boris = make_student(email="boris@test.local")

    def test_helper_finds_own_and_hides_foreign(self):
        from django.http import Http404

        lesson = make_lesson(self.anna)
        found = own_object_or_404(self.anna, Lesson.objects.all(), pk=lesson.pk)
        self.assertEqual(found, lesson)
        with self.assertRaises(Http404):
            own_object_or_404(self.boris, Lesson.objects.all(), pk=lesson.pk)
