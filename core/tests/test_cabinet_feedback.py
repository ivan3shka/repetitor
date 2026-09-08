"""Кабинет: лента обратной связи и экран домашних заданий. §7 ТЗ."""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import ActionKind
from core.models import Attachment, Message
from core.tests.base import MediaTestCase
from core.tests.factories import (
    PASSWORD,
    make_homework,
    make_image_bytes,
    make_student,
    make_truncated_upload,
    make_tutor,
    make_upload,
)


class FeedbackViewTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.client.login(username=self.student.email, password=PASSWORD)
        self.url = reverse("feedback")

    def test_empty_thread_has_its_own_screen(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Здесь пока пусто")

    def test_message_with_files_lands_in_the_thread(self):
        response = self.client.post(
            self.url,
            {"text": "Не понимаю задачу 9", "files": [make_upload("page1.jpg")]},
        )
        self.assertRedirects(response, self.url)

        message = Message.objects.get()
        self.assertEqual(message.author, self.student)
        self.assertEqual(message.thread.student, self.student)
        self.assertEqual(message.attachments.count(), 1)

    def test_empty_message_is_not_accepted(self):
        response = self.client.post(self.url, {"text": "   "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Message.objects.count(), 0)
        self.assertContains(response, "Напишите что-нибудь или приложите файл")

    def test_too_big_file_is_not_uploaded(self):
        """Тяжёлый файл до базы не доходит: форма отдаёт понятную ошибку."""
        content = make_image_bytes()
        padded = content + b"\x00" * (10 * 1024 * 1024)
        response = self.client.post(
            self.url,
            {
                "text": "Работа",
                "files": [SimpleUploadedFile("huge.jpg", padded, "image/jpeg")],
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Attachment.objects.count(), 0)
        self.assertContains(response, "а можно не больше")

    def test_truncated_photo_gives_a_form_error_not_a_500(self):
        """Недокачанное фото — обычная ошибка над формой.

        Обрыв виден только при распаковке, уже внутри services. Раньше
        оттуда наружу уходил OSError и страница падала в 500.
        """
        response = self.client.post(
            self.url,
            {"text": "Работа", "files": [make_truncated_upload("работа.jpg")]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "не удалось прочитать")
        self.assertEqual(Message.objects.count(), 0, "полусохранённого сообщения быть не должно")
        self.assertEqual(Attachment.objects.count(), 0)

    def test_heic_arrives_as_jpg(self):
        upload = SimpleUploadedFile(
            "IMG_0001.heic", make_image_bytes("HEIF", (3000, 2000)), "image/heic"
        )
        self.client.post(self.url, {"text": "Фото тетради", "files": [upload]})

        attachment = Attachment.objects.get()
        self.assertEqual(attachment.mime, "image/jpeg")
        self.assertEqual(attachment.original_name, "IMG_0001.jpg")
        self.assertTrue(attachment.file.name.endswith(".jpg"))

    def test_submission_is_tied_to_the_homework(self):
        homework = make_homework(self.student)
        self.client.post(
            self.url,
            {
                "text": "Готово",
                "homework": homework.pk,
                "files": [make_upload("solution.jpg")],
            },
        )
        message = Message.objects.get()
        self.assertEqual(message.homework, homework)
        self.assertTrue(message.is_submission)

    def test_stranger_homework_cannot_be_chosen(self):
        """Подставленный чужой id не проходит: его просто нет в списке (§13 ТЗ)."""
        stranger = make_student(email="other@test.local", full_name="Пётр Ким")
        alien = make_homework(stranger)

        response = self.client.post(
            self.url, {"text": "Готово", "homework": alien.pk}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Message.objects.count(), 0)

    def test_thread_shows_only_own_messages(self):
        stranger = make_student(email="other@test.local", full_name="Пётр Ким")
        services.post_message(student=stranger, author=stranger, text="Секрет соседа")
        services.post_message(student=self.student, author=self.student, text="Мой вопрос")

        response = self.client.get(self.url)
        self.assertContains(response, "Мой вопрос")
        self.assertNotContains(response, "Секрет соседа")


class UnreadTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()

    def test_tutor_answer_raises_the_student_counter(self):
        services.post_message(student=self.student, author=self.tutor, text="Смотри замену")
        thread = services.get_thread(self.student)
        self.assertEqual(thread.unread_for_student, 1)
        self.assertEqual(thread.unread_for_tutor, 0)

    def test_student_question_raises_the_tutor_counter(self):
        services.post_message(student=self.student, author=self.student, text="Вопрос")
        thread = services.get_thread(self.student)
        self.assertEqual(thread.unread_for_tutor, 1)
        self.assertEqual(thread.unread_for_student, 0)

    def test_banner_on_the_home_page_and_its_disappearance(self):
        services.post_message(student=self.student, author=self.tutor, text="Ответ")
        self.client.login(username=self.student.email, password=PASSWORD)

        response = self.client.get(reverse("cabinet"))
        self.assertContains(response, "Репетитор ответил вам")

        # Открыли ленту — счётчик обнулился, плашка ушла.
        self.client.get(reverse("feedback"))
        response = self.client.get(reverse("cabinet"))
        self.assertNotContains(response, "Репетитор ответил вам")

    def test_reading_marks_only_the_other_side_messages(self):
        mine = services.post_message(student=self.student, author=self.student, text="Вопрос")
        answer = services.post_message(student=self.student, author=self.tutor, text="Ответ")

        services.mark_thread_read(self.student, self.student)

        mine.refresh_from_db()
        answer.refresh_from_db()
        self.assertIsNone(mine.read_at)
        self.assertIsNotNone(answer.read_at)


class HomeworkScreenTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.client.login(username=self.student.email, password=PASSWORD)

    def test_empty_list_has_its_own_screen(self):
        response = self.client.get(reverse("homework_list"))
        self.assertContains(response, "Пока ничего не задано")

    def test_statuses_walk_from_not_submitted_to_checked(self):
        homework = make_homework(self.student)
        url = reverse("homework_list")

        self.assertContains(self.client.get(url), "Не сдано")

        services.post_message(
            student=self.student,
            author=self.student,
            text="Решил",
            homework=homework,
            is_submission=True,
        )
        self.assertContains(self.client.get(url), "Сдано, ждёт проверки")

        services.post_message(
            student=self.student, author=self.tutor, text="Всё верно", homework=homework
        )
        self.assertContains(self.client.get(url), "Проверено")

    def test_new_submission_returns_the_homework_to_unchecked(self):
        """Дослал ещё лист — работа снова ждёт проверки."""
        homework = make_homework(self.student)
        services.post_message(
            student=self.student,
            author=self.student,
            homework=homework,
            text="Первая часть",
            is_submission=True,
        )
        services.post_message(
            student=self.student, author=self.tutor, homework=homework, text="Ок"
        )
        services.post_message(
            student=self.student,
            author=self.student,
            homework=homework,
            text="Вторая часть",
            is_submission=True,
        )

        card = services.homework_card(homework)
        self.assertTrue(card.is_submitted)
        self.assertFalse(card.is_checked)

    def test_homework_card_shows_the_task_file(self):
        homework = make_homework(self.student, text="Задачи 4–9")
        services.save_attachments(
            homework, [make_upload("variant.jpg")], uploaded_by=self.tutor
        )

        response = self.client.get(reverse("homework", args=[homework.pk]))
        self.assertContains(response, "Задачи 4–9")
        self.assertContains(response, "variant.jpg")
        self.assertContains(response, reverse("attachment", args=[homework.attachments.get().pk]))

    def test_stranger_homework_is_not_found(self):
        stranger = make_student(email="other@test.local", full_name="Пётр Ким")
        alien = make_homework(stranger)
        self.assertEqual(
            self.client.get(reverse("homework", args=[alien.pk])).status_code, 404
        )

    def test_list_shows_only_own_homework(self):
        stranger = make_student(email="other@test.local", full_name="Пётр Ким")
        make_homework(stranger, text="Чужое задание")
        make_homework(self.student, text="Моё задание")

        response = self.client.get(reverse("homework_list"))
        self.assertContains(response, "Моё задание")
        self.assertNotContains(response, "Чужое задание")

    def test_overdue_homework_stays_in_the_list(self):
        """Просроченное не исчезает: на главной его нет, а в списке видно."""
        make_homework(
            self.student,
            text="Старое задание",
            due_at_utc=timezone.now() - timedelta(days=3),
        )
        self.assertNotContains(self.client.get(reverse("cabinet")), "Старое задание")
        self.assertContains(self.client.get(reverse("homework_list")), "Старое задание")


class MessageThrottleTests(MediaTestCase):
    """Порог на сообщения в ленту: каждое будит репетитора уведомлением."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.limit, _window = services.ACTION_LIMITS[ActionKind.MESSAGE]

    def _post(self, number):
        return services.post_message(
            student=self.student, author=self.student, text=f"вопрос {number}"
        )

    def test_first_messages_go_through(self):
        for number in range(self.limit):
            self._post(number)
        self.assertEqual(Message.objects.count(), self.limit)

    def test_the_next_one_is_refused(self):
        for number in range(self.limit):
            self._post(number)
        with self.assertRaises(ValidationError):
            self._post(self.limit)
        self.assertEqual(Message.objects.count(), self.limit)

    def test_the_tutor_is_not_limited(self):
        """Ограничение бережёт репетитора, а не мешает ему отвечать."""
        for number in range(self.limit + 5):
            services.post_message(
                student=self.student, author=self.tutor, text=f"ответ {number}"
            )
        self.assertEqual(Message.objects.count(), self.limit + 5)

    def test_another_student_is_not_affected(self):
        other = make_student(email="boris@test.local")
        for number in range(self.limit):
            self._post(number)
        services.post_message(student=other, author=other, text="мне ещё можно")
        self.assertEqual(Message.objects.count(), self.limit + 1)

    def test_the_form_shows_the_refusal_instead_of_a_crash(self):
        for number in range(self.limit):
            self._post(number)
        self.client.force_login(self.student)
        response = self.client.post(reverse("feedback"), {"text": "ещё вопрос"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Слишком много сообщений подряд")
        self.assertEqual(Message.objects.count(), self.limit)
