"""Кабинет репетитора: домашки. §16 ТЗ.

Проверяем три вещи: задание создаётся к уроку, список показывает то, чего
ждут, и проверка работы даёт ученику ровно то же, что ответ реплаем в боте
и ответ из ленты в админке (§2 ТЗ).
"""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import NotificationKind
from core.models import Homework, Message, Notification
from core.tests.base import MediaTestCase
from core.tests.factories import (
    make_homework,
    make_lesson,
    make_student,
    make_tutor,
    make_upload,
)


def in_days(days, hour=10):
    """Момент через столько-то дней, ровно в указанный час по UTC."""
    return (timezone.now() + timedelta(days=days)).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )


def submit(student, homework, text="Вот решение"):
    """Сдача работы учеником — так же, как это делает кабинет и бот."""
    return services.post_message(
        student=student,
        author=student,
        text=text,
        homework=homework,
        is_submission=True,
    )


class HomeworkCreateTests(MediaTestCase):
    """Новое задание к уроку: текст, файлы и срок."""

    def setUp(self):
        super().setUp()
        # Пояс репетитора не UTC нарочно: срок он вводит по-своему, а в базе
        # обязан оказаться UTC (§15 ТЗ).
        self.tutor = make_tutor(timezone="America/Argentina/Buenos_Aires")
        self.student = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.client.force_login(self.tutor)
        self.lesson = make_lesson(self.student, starts_at_utc=in_days(-2))
        self.url = reverse("tutor_homework_new", args=[self.student.pk])

    def test_form_offers_only_this_students_lessons(self):
        boris = make_student(email="boris@test.local")
        foreign = make_lesson(boris, starts_at_utc=in_days(-2))

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{self.lesson.pk}"')
        self.assertNotContains(response, f'value="{foreign.pk}"')

    def test_homework_is_created_with_files(self):
        response = self.client.post(
            self.url,
            {
                "lesson": self.lesson.pk,
                "text": "Параграф 12, задачи 4–9",
                "due_at": "2026-10-01T20:00",
                "files": [make_upload("variant.jpg")],
            },
        )

        homework = Homework.objects.get()
        self.assertRedirects(
            response, reverse("tutor_homework_card", args=[homework.pk])
        )
        self.assertEqual(homework.lesson, self.lesson)
        self.assertEqual(homework.text, "Параграф 12, задачи 4–9")
        self.assertEqual(homework.attachments.count(), 1)
        self.assertEqual(homework.attachments.first().uploaded_by, self.tutor)

    def test_deadline_is_read_in_the_tutors_timezone_and_stored_in_utc(self):
        self.client.post(
            self.url,
            {
                "lesson": self.lesson.pk,
                "text": "Параграф 12",
                "due_at": "2026-10-01T20:00",
            },
        )

        # Буэнос-Айрес — это UTC-3, поэтому 20:00 у репетитора это 23:00 UTC.
        due = Homework.objects.get().due_at_utc
        self.assertEqual(due.isoformat(), "2026-10-01T23:00:00+00:00")

    def test_task_without_text_and_files_is_refused(self):
        response = self.client.post(
            self.url,
            {"lesson": self.lesson.pk, "text": "  ", "due_at": "2026-10-01T20:00"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Homework.objects.count(), 0)
        self.assertContains(response, "Напишите задание или приложите файл")

    def test_someone_elses_lesson_is_refused(self):
        boris = make_student(email="boris@test.local")
        foreign = make_lesson(boris, starts_at_utc=in_days(-2))

        response = self.client.post(
            self.url,
            {"lesson": foreign.pk, "text": "Параграф 12", "due_at": "2026-10-01T20:00"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Homework.objects.count(), 0)

    def test_the_new_task_is_immediately_visible_to_the_student(self):
        self.client.post(
            self.url,
            {
                "lesson": self.lesson.pk,
                "text": "Параграф 12, задачи 4–9",
                "due_at": (timezone.now() + timedelta(days=3)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
            },
        )

        self.client.force_login(self.student)
        self.assertContains(
            self.client.get(reverse("homework_list")), "Параграф 12"
        )

    def test_student_cannot_assign_homework_to_himself(self):
        self.client.force_login(self.student)
        response = self.client.post(
            self.url,
            {"lesson": self.lesson.pk, "text": "Ничего", "due_at": "2026-10-01T20:00"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Homework.objects.count(), 0)

    def test_without_lessons_the_page_explains_itself(self):
        """Домашка задаётся к уроку: без уроков привязывать её не к чему."""
        self.lesson.delete()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Уроков у ученика пока нет")

    def test_unknown_student_is_404(self):
        url = reverse("tutor_homework_new", args=[999999])
        self.assertEqual(self.client.get(url).status_code, 404)


class HomeworkQueueTests(MediaTestCase):
    """Список: что ждёт проверки, что не сдано, что ещё в работе."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.client.force_login(self.tutor)
        self.anna = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.boris = make_student(email="boris@test.local", full_name="Борис Петров")
        self.url = reverse("tutor_homework")

    def get_page(self, **params):
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        return response

    def test_submitted_work_waits_for_checking(self):
        homework = make_homework(self.anna, text="Параграф 12")
        submit(self.anna, homework)

        body = self.get_page().content.decode()
        self.assertIn("Параграф 12", body)
        self.assertLess(body.index("Ждут проверки"), body.index("Параграф 12"))

    def test_checked_work_leaves_the_queue(self):
        homework = make_homework(self.anna, text="Параграф 12")
        submit(self.anna, homework)
        services.reply_in_thread(
            self.anna, self.tutor, text="Всё верно", homework=homework
        )

        response = self.get_page()
        self.assertNotContains(response, "Параграф 12")
        self.assertContains(response, "Непроверенных работ нет")

    def test_overdue_without_a_submission_is_a_debt(self):
        make_homework(
            self.anna, text="Параграф 13", due_at_utc=timezone.now() - timedelta(days=1)
        )

        body = self.get_page().content.decode()
        self.assertLess(body.index("Не сдано"), body.index("Параграф 13"))

    def test_assigned_task_with_time_left_is_in_progress(self):
        make_homework(
            self.anna, text="Параграф 14", due_at_utc=timezone.now() + timedelta(days=3)
        )

        body = self.get_page().content.decode()
        self.assertLess(body.index("Ещё в работе"), body.index("Параграф 14"))

    def test_filter_leaves_one_student(self):
        make_homework(self.anna, text="Задание Анны")
        make_homework(self.boris, text="Задание Бориса")

        response = self.get_page(student=self.anna.pk)
        self.assertContains(response, "Задание Анны")
        self.assertNotContains(response, "Задание Бориса")

    def test_broken_filter_shows_everything_instead_of_crashing(self):
        make_homework(self.anna, text="Задание Анны")
        self.assertContains(self.get_page(student="кто-нибудь"), "Задание Анны")

    def test_empty_states_are_drawn(self):
        response = self.get_page()
        self.assertContains(response, "Непроверенных работ нет")
        self.assertContains(response, "Долгов нет")

    def test_row_leads_to_the_card(self):
        homework = make_homework(self.anna)
        self.assertContains(
            self.get_page(), reverse("tutor_homework_card", args=[homework.pk])
        )

    def test_new_task_is_offered_only_when_a_student_is_chosen(self):
        """Задание задаётся конкретному человеку — без выбора кнопке некуда вести."""
        self.assertNotContains(self.get_page(), "Задать домашку")
        self.assertContains(
            self.get_page(student=self.anna.pk),
            reverse("tutor_homework_new", args=[self.anna.pk]),
        )


class HomeworkCheckTests(MediaTestCase):
    """Проверка работы: комментарий с файлом и статус."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.client.force_login(self.tutor)
        self.homework = make_homework(self.student, text="Параграф 12, задачи 4–9")
        self.url = reverse("tutor_homework_card", args=[self.homework.pk])

    def get_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response

    def test_card_shows_the_task_and_who_it_is_for(self):
        response = self.get_page()
        self.assertContains(response, "Параграф 12")
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, "Не сдано")

    def test_submitted_work_is_shown(self):
        submit(self.student, self.homework, text="Вот моё решение")
        response = self.get_page()
        self.assertContains(response, "Вот моё решение")
        self.assertContains(response, "Сдано, ждёт проверки")

    def test_nothing_submitted_has_its_own_screen(self):
        self.assertContains(self.get_page(), "ученик пока ничего не присылал")

    def test_check_makes_the_task_checked(self):
        submit(self.student, self.homework)
        response = self.client.post(self.url, {"text": "Всё верно, кроме девятой"})
        self.assertRedirects(response, self.url)

        self.assertTrue(services.homework_card(self.homework).is_checked)
        self.assertContains(self.get_page(), "Проверено")

    def test_check_reaches_the_student_as_homework_checked(self):
        submit(self.student, self.homework)
        self.client.post(self.url, {"text": "Всё верно"})

        notification = Notification.objects.get(
            user=self.student, kind=NotificationKind.HOMEWORK_CHECKED
        )
        self.assertIn("домашк", notification.text.lower())

    def test_check_is_the_same_message_as_a_reply_in_the_bot(self):
        """Одно действие — один результат, откуда бы его ни сделали (§2 ТЗ)."""
        submit(self.student, self.homework)
        self.client.post(self.url, {"text": "Всё верно"})

        message = Message.objects.filter(author=self.tutor).get()
        self.assertEqual(message.homework, self.homework)
        self.assertEqual(message.thread.student, self.student)
        # И в ленте ученика оно же: другого места для сообщений нет (§3 ТЗ).
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("feedback")), "Всё верно")

    def test_check_carries_files(self):
        submit(self.student, self.homework)
        self.client.post(
            self.url, {"text": "Разбор", "files": [make_upload("review.jpg")]}
        )

        message = Message.objects.filter(author=self.tutor).get()
        self.assertEqual(message.attachments.count(), 1)

    def test_a_new_submission_makes_the_task_wait_again(self):
        """Дослал ещё лист — работа снова ждёт проверки."""
        submit(self.student, self.homework)
        self.client.post(self.url, {"text": "Почти"})
        submit(self.student, self.homework, text="Переделал")

        self.assertFalse(services.homework_card(self.homework).is_checked)
        self.assertContains(self.get_page(), "Сдано, ждёт проверки")

    def test_empty_check_is_not_accepted(self):
        response = self.client.post(self.url, {"text": "   "})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Message.objects.count(), 0)
        self.assertContains(response, "Пустую проверку ученику отправлять незачем")

    def test_check_marks_the_thread_read(self):
        submit(self.student, self.homework)
        self.client.post(self.url, {"text": "Посмотрел"})

        self.assertEqual(services.get_thread(self.student).unread_for_tutor, 0)

    def test_student_cannot_open_the_card(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_student_cannot_check_his_own_work(self):
        self.client.force_login(self.student)
        response = self.client.post(self.url, {"text": "Проверено, всё отлично"})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Message.objects.count(), 0)

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        self.assertRedirects(
            self.client.get(self.url), f"{reverse('login')}?next={self.url}"
        )

    def test_unknown_homework_is_404(self):
        url = reverse("tutor_homework_card", args=[999999])
        self.assertEqual(self.client.get(url).status_code, 404)
