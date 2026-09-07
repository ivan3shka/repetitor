"""Админка: создание домашки к уроку и ответ репетитора в ленту. §8 ТЗ."""

from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from core import services
from core.models import Attachment, Homework, Message
from core.tests.base import MediaTestCase
from core.tests.factories import (
    make_homework,
    make_image_bytes,
    make_lesson,
    make_student,
    make_tutor,
    make_upload,
)


class HomeworkAdminTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.student = make_student()
        self.client.force_login(self.tutor)

    def test_homework_is_created_with_files(self):
        lesson = make_lesson(self.student)
        due = timezone.now() + timedelta(days=2)

        response = self.client.post(
            reverse("admin:core_homework_add"),
            {
                "lesson": lesson.pk,
                "text": "Параграф 12, задачи 4–9",
                "due_at_utc_0": due.strftime("%Y-%m-%d"),
                "due_at_utc_1": due.strftime("%H:%M:%S"),
                "files": [make_upload("variant.jpg"), make_upload("variant2.jpg")],
                # Пустые формы инлайна с уже загруженными файлами.
                "core-attachment-content_type-object_id-TOTAL_FORMS": "0",
                "core-attachment-content_type-object_id-INITIAL_FORMS": "0",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)

        homework = Homework.objects.get()
        self.assertEqual(homework.lesson, lesson)
        self.assertEqual(homework.attachments.count(), 2)
        self.assertEqual(homework.attachments.first().uploaded_by, self.tutor)

    def test_too_big_file_does_not_create_homework(self):
        lesson = make_lesson(self.student)
        due = timezone.now() + timedelta(days=2)
        # Тот же отказ, что и на сайте: правила живут в одном месте.
        padded = make_image_bytes() + b"\x00" * (10 * 1024 * 1024)
        huge = SimpleUploadedFile("huge.jpg", padded, "image/jpeg")

        response = self.client.post(
            reverse("admin:core_homework_add"),
            {
                "lesson": lesson.pk,
                "text": "Задание",
                "due_at_utc_0": due.strftime("%Y-%m-%d"),
                "due_at_utc_1": due.strftime("%H:%M:%S"),
                "files": [huge],
                "core-attachment-content_type-object_id-TOTAL_FORMS": "0",
                "core-attachment-content_type-object_id-INITIAL_FORMS": "0",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Homework.objects.count(), 0)

    def test_list_shows_the_state(self):
        make_homework(self.student)
        response = self.client.get(reverse("admin:core_homework_changelist"))
        self.assertContains(response, "Не сдано")


class ThreadAdminTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.student = make_student()
        self.client.force_login(self.tutor)

    def test_list_shows_students_with_unread(self):
        services.post_message(student=self.student, author=self.student, text="Вопрос")
        response = self.client.get(reverse("admin:core_thread_changelist"))
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, "Открыть и ответить")

    def test_tutor_replies_with_a_file(self):
        services.post_message(student=self.student, author=self.student, text="Вопрос")
        thread = services.get_thread(self.student)
        url = reverse("admin:core_thread_reply", args=[thread.pk])

        response = self.client.post(
            url,
            {"text": "Начни с замены t = x²", "files": [make_upload("hint.jpg")]},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)

        answer = Message.objects.filter(author=self.tutor).get()
        self.assertEqual(answer.thread, thread)
        self.assertEqual(answer.attachments.count(), 1)

        thread.refresh_from_db()
        self.assertEqual(thread.unread_for_student, 1)

    def test_opening_the_thread_clears_the_tutor_counter(self):
        services.post_message(student=self.student, author=self.student, text="Вопрос")
        thread = services.get_thread(self.student)
        self.assertEqual(thread.unread_for_tutor, 1)

        self.client.get(reverse("admin:core_thread_reply", args=[thread.pk]))

        thread.refresh_from_db()
        self.assertEqual(thread.unread_for_tutor, 0)

    def test_empty_reply_is_not_sent(self):
        thread = services.get_thread(self.student)
        response = self.client.post(
            reverse("admin:core_thread_reply", args=[thread.pk]), {"text": "  "}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Attachment.objects.count(), 0)

    def test_thread_page_shows_student_files(self):
        services.post_message(
            student=self.student,
            author=self.student,
            text="Решение",
            files=[make_upload("solution.jpg")],
        )
        thread = services.get_thread(self.student)
        response = self.client.get(reverse("admin:core_thread_reply", args=[thread.pk]))
        self.assertContains(response, "solution.jpg")
