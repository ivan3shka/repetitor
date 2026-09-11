"""Кабинет репетитора: чаты. §16 ТЗ.

Лента одна на всех — сайт, кабинет репетитора и бот пишут в неё же (§3 ТЗ).
Поэтому проверяем не только страницу, но и то, что отправленное отсюда
приходит ученику ровно тем же, чем приходит из админки и из бота.
"""

from django.urls import reverse

from core import services
from core.choices import NotificationKind
from core.models import Message, Notification
from core.tests.base import MediaTestCase
from core.tests.factories import (
    make_homework,
    make_student,
    make_tutor,
    make_upload,
)


class ChatListTests(MediaTestCase):
    """Список лент: сверху те, где ждут ответа."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.client.force_login(self.tutor)
        self.anna = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.boris = make_student(email="boris@test.local", full_name="Борис Петров")
        self.url = reverse("tutor_chats")

    def get_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response

    def test_every_student_is_listed_even_without_messages(self):
        """Первым в ленту может написать и репетитор — иначе разговор не начать."""
        response = self.get_page()
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, "Борис Петров")
        self.assertContains(response, "Переписки ещё не было")

    def test_unread_is_counted_and_stands_above_the_rest(self):
        services.post_message(student=self.boris, author=self.boris, text="Вопрос")
        body = self.get_page().content.decode()

        self.assertIn("Непрочитанных: 1", body)
        self.assertLess(body.index("Борис Петров"), body.index("Анна Соколова"))

    def test_answered_thread_drops_below_the_unread_one(self):
        services.post_message(student=self.anna, author=self.anna, text="Старый вопрос")
        services.mark_thread_read(self.anna, self.tutor)
        services.post_message(student=self.boris, author=self.boris, text="Новый вопрос")

        body = self.get_page().content.decode()
        self.assertLess(body.index("Борис Петров"), body.index("Анна Соколова"))

    def test_row_leads_to_the_thread(self):
        self.assertContains(
            self.get_page(), reverse("tutor_chat", args=[self.anna.pk])
        )

    def test_archived_student_is_not_in_the_list(self):
        make_student(email="old@test.local", full_name="Пётр Ушедший", is_archived=True)
        self.assertNotContains(self.get_page(), "Пётр Ушедший")

    def test_tutor_himself_is_not_in_the_list(self):
        self.assertNotContains(self.get_page(), self.tutor.full_name)

    def test_without_students_it_says_so(self):
        self.anna.delete()
        self.boris.delete()
        self.assertContains(self.get_page(), "Учеников пока нет")


class ChatTests(MediaTestCase):
    """Переписка с учеником и ответ с файлами."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.client.force_login(self.tutor)
        self.url = reverse("tutor_chat", args=[self.student.pk])

    def get_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response

    def test_empty_thread_has_its_own_screen(self):
        self.assertContains(self.get_page(), "Переписки ещё не было")

    def test_messages_are_shown(self):
        services.post_message(
            student=self.student, author=self.student, text="Не понял третью задачу"
        )
        self.assertContains(self.get_page(), "Не понял третью задачу")

    def test_opening_the_thread_marks_it_read(self):
        services.post_message(student=self.student, author=self.student, text="Вопрос")
        self.get_page()

        self.assertEqual(services.get_thread(self.student).unread_for_tutor, 0)

    def test_reply_lands_in_the_same_thread_the_student_sees(self):
        response = self.client.post(self.url, {"text": "Смотри пример на странице 12"})
        self.assertRedirects(response, self.url)

        message = Message.objects.get()
        self.assertEqual(message.author, self.tutor)
        self.assertEqual(message.thread.student, self.student)
        # Та же лента, что открывается у ученика в кабинете (§3 ТЗ).
        self.client.force_login(self.student)
        self.assertContains(
            self.client.get(reverse("feedback")), "Смотри пример на странице 12"
        )

    def test_plain_reply_is_a_thread_reply_for_the_student(self):
        self.client.post(self.url, {"text": "Ответ"})

        notification = Notification.objects.get(user=self.student)
        self.assertEqual(notification.kind, NotificationKind.THREAD_REPLY)

    def test_reply_about_homework_means_it_is_checked(self):
        """То же самое, что ответ реплаем в боте с пометкой «#дз» (§10 ТЗ)."""
        homework = make_homework(self.student)
        self.client.post(self.url, {"text": "Всё верно", "homework": homework.pk})

        notification = Notification.objects.get(user=self.student)
        self.assertEqual(notification.kind, NotificationKind.HOMEWORK_CHECKED)

    def test_reply_carries_files(self):
        self.client.post(
            self.url, {"text": "Разбор", "files": [make_upload("solution.jpg")]}
        )
        self.assertEqual(Message.objects.get().attachments.count(), 1)

    def test_empty_reply_is_not_accepted(self):
        response = self.client.post(self.url, {"text": "   "})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Message.objects.count(), 0)
        self.assertContains(response, "Пустой ответ отправлять некуда")

    def test_reply_leaves_the_unread_list(self):
        """Ответил — значит прочитал: иначе лента висела бы в долгах вечно."""
        services.post_message(student=self.student, author=self.student, text="Вопрос")
        self.client.post(self.url, {"text": "Отвечаю"})

        self.assertEqual(services.get_thread(self.student).unread_for_tutor, 0)
        self.assertContains(
            self.client.get(reverse("tutor_home")), "Все сообщения прочитаны"
        )

    def test_someone_elses_homework_cannot_be_attached(self):
        """Номер домашки приходит из формы, а форму можно и подделать (§13 ТЗ)."""
        boris = make_student(email="boris@test.local")
        foreign = make_homework(boris)

        response = self.client.post(
            self.url, {"text": "Проверено", "homework": foreign.pk}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Message.objects.count(), 0)

    def test_archived_student_thread_still_opens(self):
        self.student.is_archived = True
        self.student.save(update_fields=["is_archived"])
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_student_cannot_open_a_thread_page(self):
        """Даже свою: у него для этого есть кабинет, а тут чужой раздел (§13 ТЗ)."""
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_student_cannot_write_from_here(self):
        """Иначе он писал бы в собственную ленту от имени репетитора."""
        self.client.force_login(self.student)
        response = self.client.post(self.url, {"text": "Я репетитор"})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Message.objects.count(), 0)

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        self.assertRedirects(
            self.client.get(self.url), f"{reverse('login')}?next={self.url}"
        )

    def test_unknown_student_is_404(self):
        url = reverse("tutor_chat", args=[999999])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_the_tutor_has_no_thread_of_his_own(self):
        url = reverse("tutor_chat", args=[self.tutor.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
