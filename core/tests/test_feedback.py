from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from core.models import Attachment, Homework, Message, Thread
from core.tests.base import MediaTestCase, TestCase
from core.tests.factories import make_lesson, make_student, make_tutor


class HomeworkTests(TestCase):
    def test_homework_belongs_to_lesson(self):
        student = make_student()
        lesson = make_lesson(student)
        homework = Homework.objects.create(
            lesson=lesson,
            text="Параграф 12, задачи 4–9",
            due_at_utc=timezone.now() + timedelta(days=2),
        )
        self.assertIn(homework, lesson.homeworks.all())
        self.assertEqual(homework.lesson.student, student)


class ThreadTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student()
        self.tutor = make_tutor()
        self.thread = Thread.objects.create(student=self.student)

    def test_one_thread_per_student(self):
        self.assertEqual(self.student.thread, self.thread)

    def test_messages_from_both_sides_land_in_one_thread(self):
        question = Message.objects.create(
            thread=self.thread, author=self.student, text="Не понимаю задачу 9"
        )
        answer = Message.objects.create(
            thread=self.thread, author=self.tutor, text="Начни с замены t = x²"
        )
        self.assertEqual(list(self.thread.messages.all()), [question, answer])

    def test_message_can_point_to_homework(self):
        homework = Homework.objects.create(
            lesson=make_lesson(self.student),
            text="Задачи 4–9",
            due_at_utc=timezone.now() + timedelta(days=2),
        )
        message = Message.objects.create(
            thread=self.thread,
            author=self.student,
            text="Вот моё решение",
            homework=homework,
            is_submission=True,
        )
        self.assertIn(message, homework.messages.all())

    def test_homework_removal_keeps_the_message(self):
        """Удалили задание — сообщение в ленте остаётся, просто без привязки."""
        homework = Homework.objects.create(
            lesson=make_lesson(self.student),
            due_at_utc=timezone.now() + timedelta(days=2),
        )
        message = Message.objects.create(
            thread=self.thread, author=self.student, homework=homework, text="Решение"
        )
        homework.delete()
        message.refresh_from_db()
        self.assertIsNone(message.homework)


class AttachmentTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student()
        self.tutor = make_tutor()

    def _make_file(self, name="solution.pdf"):
        return SimpleUploadedFile(name, b"%PDF-1.4 fake", content_type="application/pdf")

    def test_attachment_can_hang_on_different_models(self):
        """Generic relation: один и тот же файл-объект годится и домашке, и сообщению."""
        homework = Homework.objects.create(
            lesson=make_lesson(self.student),
            due_at_utc=timezone.now() + timedelta(days=2),
        )
        thread = Thread.objects.create(student=self.student)
        message = Message.objects.create(
            thread=thread, author=self.student, text="Работа во вложении"
        )

        on_homework = Attachment.objects.create(
            content_object=homework,
            file=self._make_file("task.pdf"),
            original_name="task.pdf",
            mime="application/pdf",
            size=13,
            uploaded_by=self.tutor,
        )
        on_message = Attachment.objects.create(
            content_object=message,
            file=self._make_file("solution.pdf"),
            original_name="solution.pdf",
            mime="application/pdf",
            size=13,
            uploaded_by=self.student,
        )

        self.assertEqual(list(homework.attachments.all()), [on_homework])
        self.assertEqual(list(message.attachments.all()), [on_message])
        self.assertEqual(on_message.content_object, message)

    def test_attachment_dies_with_its_object(self):
        thread = Thread.objects.create(student=self.student)
        message = Message.objects.create(thread=thread, author=self.student, text="Ок")
        Attachment.objects.create(
            content_object=message,
            file=self._make_file(),
            original_name="solution.pdf",
            size=13,
            uploaded_by=self.student,
        )
        message.delete()
        self.assertEqual(Attachment.objects.count(), 0)
