"""Кабинет репетитора: кого пускаем и что показываем на «Сегодня». §16 ТЗ."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import LessonStatus, RequestStatus
from core.models import Lesson, Message
from core.tests.base import TestCase
from core.tests.factories import (
    make_availability,
    make_homework,
    make_lesson,
    make_student,
    make_tutor,
)

# Все страницы раздела: доступ проверяется на каждой, а не только на главной.
TUTOR_PAGES = [
    "tutor_home",
    "tutor_students",
    "tutor_calendar",
    "tutor_chats",
    "tutor_availability",
]

UTC = ZoneInfo("UTC")


def at_noon(day):
    """Полдень указанной даты по UTC.

    Тесты про «сегодня» нельзя строить от ``now() + час``: в половине двенадцатого
    ночи такой урок попадает уже в завтра, и тест начинает падать по часам, а не
    по делу (§15 ТЗ). Пояс репетитора в тестах — UTC, поэтому полдень по UTC
    гарантированно лежит внутри его суток.
    """
    return datetime.combine(day, time(12, 0), tzinfo=UTC)


def in_days(days, hour):
    """Момент через столько-то дней, ровно в указанный час по UTC."""
    return (timezone.now() + timedelta(days=days)).astimezone(UTC).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )


def window_for(moment, hour_from=9, hour_to=13):
    """Окно доступности на тот день недели, куда попадает момент.

    Без окна свободного слота не существует, и запрос на перенос не создать.
    """
    return make_availability(
        weekday=moment.weekday(),
        time_from=time(hour_from, 0),
        time_to=time(hour_to, 0),
    )


class AccessTests(TestCase):
    """Раздел только для роли tutor."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()

    def test_anonymous_is_sent_to_login(self):
        for name in TUTOR_PAGES:
            with self.subTest(page=name):
                url = reverse(name)
                self.assertRedirects(
                    self.client.get(url), f"{reverse('login')}?next={url}"
                )

    def test_student_gets_404_not_403(self):
        """Ученику раздела не видно вовсе: 403 сообщил бы, что он существует."""
        self.client.force_login(make_student())
        for name in TUTOR_PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 404)

    def test_tutor_opens_every_page(self):
        self.client.force_login(self.tutor)
        for name in TUTOR_PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_tutor_lands_in_his_own_cabinet(self):
        """После входа репетитор попадает не в пустой кабинет ученика."""
        self.client.force_login(self.tutor)
        self.assertRedirects(self.client.get(reverse("cabinet")), reverse("tutor_home"))

    def test_student_still_lands_in_his_cabinet(self):
        self.client.force_login(make_student())
        self.assertEqual(self.client.get(reverse("cabinet")).status_code, 200)


class TodayScreenTests(TestCase):
    """«Сегодня»: уроки на два дня, непрочитанное и несданное."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.client.force_login(self.tutor)
        self.today = timezone.now().astimezone(UTC).date()

    def get_page(self):
        response = self.client.get(reverse("tutor_home"))
        self.assertEqual(response.status_code, 200)
        return response

    def test_lessons_of_all_students_are_shown(self):
        """Репетитор видит день целиком, а не по одному ученику."""
        boris = make_student(email="boris@test.local", full_name="Борис Петров")
        make_lesson(self.student, starts_at_utc=at_noon(self.today))
        make_lesson(boris, starts_at_utc=at_noon(self.today))

        response = self.get_page()
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, "Борис Петров")

    def test_tomorrow_is_shown_and_the_day_after_is_not(self):
        make_lesson(
            self.student, starts_at_utc=at_noon(self.today + timedelta(days=1))
        )
        later = make_student(email="later@test.local", full_name="Пётр Далёкий")
        make_lesson(later, starts_at_utc=at_noon(self.today + timedelta(days=2)))

        response = self.get_page()
        self.assertContains(response, "Анна Соколова")
        self.assertNotContains(response, "Пётр Далёкий")

    def test_empty_day_says_so(self):
        response = self.get_page()
        self.assertContains(response, "На сегодня уроков нет")
        self.assertContains(response, "Завтра уроков нет")

    def test_unread_message_is_shown_with_its_author(self):
        services.post_message(
            student=self.student, author=self.student, text="Не понял третью задачу"
        )

        response = self.get_page()
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, "Не понял третью задачу")

    def test_answered_thread_leaves_the_list(self):
        services.post_message(
            student=self.student, author=self.student, text="Не понял третью задачу"
        )
        services.mark_thread_read(self.student, self.tutor)

        response = self.get_page()
        self.assertContains(response, "Все сообщения прочитаны")
        self.assertNotContains(response, "Не понял третью задачу")

    def test_overdue_homework_is_shown(self):
        make_homework(
            self.student,
            text="Параграф 12, задачи 4–9",
            due_at_utc=timezone.now() - timedelta(days=1),
        )

        response = self.get_page()
        self.assertContains(response, "Параграф 12")
        self.assertContains(response, "Анна Соколова")

    def test_submitted_homework_is_not_a_debt(self):
        homework = make_homework(
            self.student,
            text="Параграф 12, задачи 4–9",
            due_at_utc=timezone.now() - timedelta(days=1),
        )
        Message.objects.create(
            thread=services.get_thread(self.student),
            author=self.student,
            text="Вот решение",
            homework=homework,
            is_submission=True,
        )

        response = self.get_page()
        self.assertNotContains(response, "Параграф 12")
        self.assertContains(response, "Долгов нет")

    def test_homework_with_a_future_deadline_is_not_a_debt(self):
        make_homework(
            self.student,
            text="Параграф 13",
            due_at_utc=timezone.now() + timedelta(days=2),
        )
        self.assertNotContains(self.get_page(), "Параграф 13")

    def test_old_debt_is_history_not_todays_business(self):
        make_homework(
            self.student,
            text="Параграф 1",
            due_at_utc=timezone.now() - timedelta(days=30),
        )
        self.assertNotContains(self.get_page(), "Параграф 1")


class SectionStubTests(TestCase):
    """Пустые разделы не висят молча: они говорят, где то же самое сейчас."""

    def setUp(self):
        super().setUp()
        self.client.force_login(make_tutor())

    def test_stub_explains_itself_and_leads_to_admin(self):
        response = self.client.get(reverse("tutor_chats"))
        self.assertContains(response, "Этот экран ещё не сделан")
        self.assertContains(response, reverse("admin:core_thread_changelist"))

    def test_navigation_links_every_section(self):
        response = self.client.get(reverse("tutor_home"))
        for name in TUTOR_PAGES:
            with self.subTest(page=name):
                self.assertContains(response, f'href="{reverse(name)}"')


class PendingRequestsTests(TestCase):
    """Запросы на перенос: видны первыми и решаются прямо с экрана. §16 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(
            email="anna@test.local", full_name="Анна Соколова", timezone="UTC"
        )
        self.client.force_login(self.tutor)

        self.lesson = make_lesson(self.student, starts_at_utc=in_days(5, 10))
        self.slot = in_days(7, 10)
        window_for(self.slot)
        self.request = services.request_move(
            self.lesson, self.slot, comment="Уезжаю к врачу"
        )
        self.url = reverse("tutor_resolve", args=[self.request.pk])

    def get_page(self):
        response = self.client.get(reverse("tutor_home"))
        self.assertEqual(response.status_code, 200)
        return response

    def test_request_is_shown_with_everything_needed_to_decide(self):
        response = self.get_page()
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, "Просит перенести")
        self.assertContains(response, "Уезжаю к врачу")
        self.assertContains(response, "Подтвердить")
        self.assertContains(response, "Отклонить")

    def test_block_stands_above_everything_else(self):
        """Пока решения нет, у ученика висит неясность, — значит, это первым."""
        body = self.get_page().content.decode()
        self.assertLess(body.index("Ждут решения"), body.index("Уроки"))
        self.assertLess(body.index("Ждут решения"), body.index("Непрочитанные"))

    def test_empty_queue_says_so_in_one_line(self):
        services.resolve_reschedule(self.request, approved=False)
        self.assertContains(self.get_page(), "Ничего не ждёт решения")

    def test_approve_moves_the_lesson(self):
        response = self.client.post(self.url, {"approve": "yes"}, follow=True)

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.MOVED)
        self.assertTrue(
            Lesson.objects.filter(
                student=self.student,
                starts_at_utc=self.slot,
                status=LessonStatus.PLANNED,
            ).exists()
        )
        self.assertContains(response, "Перенос подтверждён")

    def test_reject_keeps_the_lesson_and_carries_the_comment(self):
        response = self.client.post(
            self.url, {"reject": "yes", "comment": "В это время занят"}, follow=True
        )

        self.request.refresh_from_db()
        self.lesson.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.REJECTED)
        self.assertEqual(self.request.tutor_comment, "В это время занят")
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)
        self.assertContains(response, "Запрос отклонён")

    def test_a_taken_slot_is_explained_instead_of_crashing(self):
        """Пока запрос ждал, время мог занять другой ученик (§15 ТЗ)."""
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.slot)

        response = self.client.post(self.url, {"approve": "yes"}, follow=True)

        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.PENDING)
        self.assertContains(response, "уже занято")

    def test_second_decision_does_not_happen_twice(self):
        self.client.post(self.url, {"reject": "yes"})
        response = self.client.post(self.url, {"approve": "yes"}, follow=True)

        self.request.refresh_from_db()
        self.lesson.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.REJECTED)
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)
        self.assertContains(response, "уже решён")

    def test_student_cannot_decide_his_own_request(self):
        self.client.force_login(self.student)
        response = self.client.post(self.url, {"approve": "yes"})

        self.assertEqual(response.status_code, 404)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.PENDING)

    def test_anonymous_cannot_decide(self):
        self.client.logout()
        response = self.client.post(self.url, {"approve": "yes"})

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.PENDING)

    def test_get_decides_nothing(self):
        """Решение меняет расписание и пишет ученику — по ссылке так нельзя."""
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 405)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.PENDING)

    def test_unknown_request_is_404(self):
        response = self.client.post(reverse("tutor_resolve", args=[999999]))
        self.assertEqual(response.status_code, 404)
