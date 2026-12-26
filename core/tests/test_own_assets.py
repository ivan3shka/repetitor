"""Страницы грузят только своё, а чужое запрещает заголовок CSP."""

import re

from django.urls import reverse

from core import services
from core.models import Direction
from core.tests.base import TestCase
from core.tests.factories import (
    make_availability,
    make_homework,
    make_lesson,
    make_student,
    make_tutor,
)

# Чем страница может что-то загрузить. Обычные ссылки <a> сюда не входят, как и
# canonical с alternate: это подсказки поисковикам, браузер по ним не ходит.
LOADED = re.compile(
    r"<(?:script|img|iframe|link(?! rel=\"(?:canonical|alternate)\")|source)\b"
    r"[^>]*?\s(?:src|href)=\"([^\"]*)\""
)
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\ssrc=)[^>]*>")
INLINE_HANDLER = re.compile(r"<[^>]+\son[a-z]+=\"")


class OwnAssetsTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        for slug in ("oge", "oge-informatics", "school"):
            Direction.objects.create(title_ru=slug, slug=slug)
        self.student = make_student()
        make_availability()
        self.homework = make_homework(self.student)
        self.lesson = make_lesson(self.student)
        services.post_message(self.student, self.student, text="Вопрос")

    def pages(self):
        """Пары «кто смотрит, адрес»: все виды страниц сайта."""
        student, tutor, lesson = self.student, self.tutor, self.lesson.pk
        yield from ((None, url) for url in ("/ru/", "/es/", "/ru/privacy/", "/ru/login/"))
        yield from ((None, f"/ru/{slug}/") for slug in ("oge", "oge-informatics", "school"))
        for name in (
            "cabinet",
            "schedule",
            "homework_list",
            "feedback",
            "review",
            "profile",
            "password_change",
        ):
            yield student, reverse(name)
        yield student, reverse("lesson", args=[lesson])
        yield student, reverse("reschedule", args=[lesson])
        yield student, reverse("homework", args=[self.homework.pk])
        for name in (
            "tutor_home",
            "tutor_students",
            "tutor_calendar",
            "tutor_chats",
            "tutor_homework",
            "tutor_availability",
            "tutor_window_new",
            "tutor_lesson_new",
        ):
            yield tutor, reverse(name)
        yield tutor, reverse("tutor_calendar") + "?view=week"
        yield tutor, reverse("tutor_lesson", args=[lesson])
        yield tutor, reverse("tutor_student", args=[student.pk])
        yield tutor, reverse("tutor_chat", args=[student.pk])
        yield tutor, reverse("tutor_homework_card", args=[self.homework.pk])
        yield tutor, reverse("admin:index")
        yield tutor, reverse("admin:core_lesson_changelist")
        yield tutor, reverse("admin:core_user_change", args=[student.pk])

    def test_every_page_loads_only_its_own_files(self):
        for user, url in self.pages():
            with self.subTest(url=url):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()

                loaded = LOADED.findall(html)
                self.assertTrue(loaded)
                foreign = [link for link in loaded if not re.match(r"/(?!/)", link)]
                self.assertEqual(foreign, [])
                self.assertEqual(INLINE_SCRIPT.findall(html), [])
                self.assertEqual(INLINE_HANDLER.findall(html), [])

                policy = response.headers["Content-Security-Policy"]
                self.assertIn("script-src 'self';", policy)
                self.assertNotIn("http", policy)

    def test_error_page_carries_the_policy_too(self):
        response = self.client.get("/ru/net-takoy-stranitsy/")
        self.assertEqual(response.status_code, 404)
        self.assertIn("Content-Security-Policy", response.headers)
