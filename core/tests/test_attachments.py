"""Отдача файлов: чужой не скачивается, из media напрямую ничего не берётся."""

from django.urls import reverse

from core import services
from core.tests.base import MediaTestCase
from core.tests.factories import (
    PASSWORD,
    make_homework,
    make_student,
    make_tutor,
    make_upload,
)


class AttachmentAccessTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.stranger = make_student(email="other@test.local", full_name="Пётр Ким")

        self.homework = make_homework(self.student)
        self.homework_file = services.save_attachments(
            self.homework, [make_upload("task.jpg")], uploaded_by=self.tutor
        )[0]

        message = services.post_message(
            student=self.student,
            author=self.student,
            text="Вот решение",
            files=[make_upload("solution.jpg")],
        )
        self.message_file = message.attachments.first()

    def url(self, attachment):
        return reverse("attachment", args=[attachment.pk])

    def login(self, user):
        self.client.login(username=user.email, password=PASSWORD)

    def test_student_gets_his_own_files(self):
        self.login(self.student)
        for attachment in (self.homework_file, self.message_file):
            with self.subTest(file=attachment.original_name):
                response = self.client.get(self.url(attachment))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(b"".join(response.streaming_content))

    def test_stranger_gets_nothing(self):
        """Чужой файл не скачивается. 404, а не 403: о его существовании не сообщаем."""
        self.login(self.stranger)
        for attachment in (self.homework_file, self.message_file):
            with self.subTest(file=attachment.original_name):
                self.assertEqual(self.client.get(self.url(attachment)).status_code, 404)

    def test_guest_is_sent_to_login(self):
        response = self.client.get(self.url(self.message_file))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_tutor_sees_everything(self):
        self.login(self.tutor)
        for attachment in (self.homework_file, self.message_file):
            with self.subTest(file=attachment.original_name):
                self.assertEqual(self.client.get(self.url(attachment)).status_code, 200)

    def test_original_name_survives_the_round_trip(self):
        self.login(self.student)
        response = self.client.get(self.url(self.message_file))
        self.assertIn("solution.jpg", response["Content-Disposition"])

    def test_broken_name_does_not_break_the_download(self):
        """Имена, попавшие в базу до проверки, тоже должны отдаваться.

        Перевод строки в Content-Disposition — это BadHeaderError и 500.
        """
        self.message_file.original_name = "solution\n.jpg"
        self.message_file.save(update_fields=["original_name"])

        self.login(self.student)
        response = self.client.get(self.url(self.message_file))
        self.assertEqual(response.status_code, 200)
        self.assertIn("solution.jpg", response["Content-Disposition"])

    def test_file_on_disk_has_another_name(self):
        """В media лежит случайное имя: имя от пользователя туда не попадает."""
        self.assertNotIn("solution", self.message_file.file.name)
        self.assertEqual(self.message_file.original_name, "solution.jpg")
