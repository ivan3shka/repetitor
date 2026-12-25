"""Кабинет репетитора: кого пускаем, «Сегодня» и раздел «Ученики». §16 ТЗ."""

import re
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from django.template.defaultfilters import date as date_filter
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
    "tutor_homework",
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


class NavigationTests(TestCase):
    """Навигация ведёт во все разделы, и заглушек среди них не осталось."""

    def setUp(self):
        super().setUp()
        self.client.force_login(make_tutor())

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


class StudentsListTests(TestCase):
    """Список учеников: по строке видно, надо ли заходить внутрь. §16 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.client.force_login(self.tutor)
        self.student = make_student(
            email="anna@test.local", full_name="Анна Соколова", timezone="UTC"
        )
        profile = self.student.student_profile
        profile.grade = "9 класс"
        profile.save()

    def get_page(self):
        response = self.client.get(reverse("tutor_students"))
        self.assertEqual(response.status_code, 200)
        return response

    def test_row_shows_name_grade_and_mode(self):
        response = self.get_page()
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, "9 класс")
        self.assertContains(response, "Онлайн")

    def test_row_leads_to_the_card(self):
        self.assertContains(
            self.get_page(), reverse("tutor_student", args=[self.student.pk])
        )

    def test_next_lesson_is_shown(self):
        make_lesson(self.student, starts_at_utc=in_days(3, 15))
        self.assertContains(self.get_page(), "Ближайший урок")

    def test_without_lessons_it_says_so(self):
        self.assertContains(self.get_page(), "Ближайших уроков нет")

    def test_past_lesson_is_not_the_next_one(self):
        make_lesson(self.student, starts_at_utc=in_days(-3, 15))
        self.assertContains(self.get_page(), "Ближайших уроков нет")

    def test_unread_message_is_marked(self):
        services.post_message(
            student=self.student, author=self.student, text="Вопрос"
        )
        self.assertContains(self.get_page(), "Непрочитанных: 1")

    def test_overdue_homework_is_marked(self):
        make_homework(self.student, due_at_utc=timezone.now() - timedelta(days=1))
        self.assertContains(self.get_page(), "Не сдано домашек: 1")

    def test_quiet_student_has_no_red_marks(self):
        response = self.get_page()
        self.assertNotContains(response, "Непрочитанных:")
        self.assertNotContains(response, "Не сдано домашек:")

    def test_archived_are_listed_separately_and_below(self):
        make_student(
            email="old@test.local", full_name="Пётр Ушедший", is_archived=True
        )
        body = self.get_page().content.decode()

        self.assertIn("В архиве", body)
        self.assertLess(body.index("Анна Соколова"), body.index("В архиве"))
        self.assertLess(body.index("В архиве"), body.index("Пётр Ушедший"))

    def test_without_archived_the_block_does_not_appear(self):
        self.assertNotContains(self.get_page(), "В архиве")

    def test_empty_list_says_where_students_come_from(self):
        self.student.delete()
        self.assertContains(self.get_page(), "Учеников пока нет")

    def test_tutor_himself_is_not_in_the_list(self):
        self.assertNotContains(self.get_page(), self.tutor.full_name)


class StudentCardTests(TestCase):
    """Карточка ученика: всё про одного человека на одной странице. §16 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.client.force_login(self.tutor)
        self.student = make_student(
            email="anna@test.local", full_name="Анна Соколова", timezone="Europe/Moscow"
        )
        profile = self.student.student_profile
        profile.grade = "9 класс"
        profile.goal = "Поступление в UBA"
        profile.meet_link = "https://meet.example.com/anna"
        profile.my_notes = "Боится дробей"
        profile.save()
        self.url = reverse("tutor_student", args=[self.student.pk])

    def get_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response

    def test_profile_is_shown_whole(self):
        response = self.get_page()
        self.assertContains(response, "anna@test.local")
        self.assertContains(response, "9 класс")
        self.assertContains(response, "Поступление в UBA")
        self.assertContains(response, "Europe/Moscow")
        self.assertContains(response, "https://meet.example.com/anna")

    def test_lessons_are_split_into_ahead_and_past(self):
        make_lesson(self.student, starts_at_utc=in_days(4, 10))
        make_lesson(self.student, starts_at_utc=in_days(-4, 10))

        response = self.get_page()
        self.assertContains(response, "Прошедшие")
        self.assertNotContains(response, "Впереди уроков нет")

    def test_lesson_row_carries_the_date_not_just_the_time(self):
        """Уроки тут лежат за разные дни: одного времени в строке мало."""
        starts = in_days(4, 10)
        make_lesson(self.student, starts_at_utc=starts)

        # Пояс репетитора в тесте — UTC, поэтому день в строке совпадает с UTC.
        self.assertContains(self.get_page(), date_filter(starts, "j E"))

    def test_without_lessons_both_states_are_drawn(self):
        response = self.get_page()
        self.assertContains(response, "Впереди уроков нет")
        self.assertNotContains(response, "Прошедшие")

    def test_someone_elses_lessons_are_not_here(self):
        boris = make_student(email="boris@test.local", full_name="Борис Петров")
        make_lesson(boris, starts_at_utc=in_days(4, 10))
        self.assertNotContains(self.get_page(), "Борис Петров")

    def test_homework_is_shown_with_its_state(self):
        make_homework(self.student, text="Параграф 12, задачи 4–9")
        response = self.get_page()
        self.assertContains(response, "Параграф 12")
        self.assertContains(response, "Не сдано")

    def test_messages_are_shown_with_a_link_to_the_whole_thread(self):
        services.post_message(
            student=self.student, author=self.student, text="Не понял третью задачу"
        )
        response = self.get_page()
        self.assertContains(response, "Не понял третью задачу")
        self.assertContains(response, reverse("tutor_chat", args=[self.student.pk]))

    def test_opening_the_card_does_not_mark_the_thread_read(self):
        """Хвост ленты — ещё не прочитанная лента: она читается на своей странице."""
        services.post_message(student=self.student, author=self.student, text="Вопрос")
        self.get_page()

        thread = services.get_thread(self.student)
        self.assertEqual(thread.unread_for_tutor, 1)

    def test_buttons_lead_where_promised(self):
        lesson = make_lesson(self.student, starts_at_utc=in_days(-2, 10))
        response = self.get_page()

        self.assertContains(
            response, reverse("tutor_homework_new", args=[self.student.pk])
        )
        self.assertContains(
            response, f"{reverse('tutor_lesson_new')}?student={self.student.pk}"
        )

    def test_notes_are_shown_and_saved(self):
        self.assertContains(self.get_page(), "Боится дробей")

        response = self.client.post(self.url, {"my_notes": "Разобрались с дробями"})
        self.assertRedirects(response, self.url)

        self.student.student_profile.refresh_from_db()
        self.assertEqual(
            self.student.student_profile.my_notes, "Разобрались с дробями"
        )

    def test_notes_are_at_hand_on_the_lesson_page(self):
        lesson = make_lesson(self.student, starts_at_utc=in_days(1, 10))
        response = self.client.get(reverse("tutor_lesson", args=[lesson.pk]))
        self.assertContains(response, "Боится дробей")

    def test_student_never_sees_the_notes(self):
        lesson = make_lesson(self.student, starts_at_utc=in_days(3, 10))
        self.client.force_login(self.student)
        for url in (
            reverse("cabinet"),
            reverse("schedule"),
            reverse("lesson", args=[lesson.pk]),
            reverse("feedback"),
            reverse("profile"),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertNotContains(response, "Боится дробей")

    def test_notes_can_be_emptied(self):
        self.client.post(self.url, {"my_notes": ""})
        self.student.student_profile.refresh_from_db()
        self.assertEqual(self.student.student_profile.my_notes, "")

    def test_archived_student_still_opens(self):
        self.student.is_archived = True
        self.student.save(update_fields=["is_archived"])
        self.assertContains(self.get_page(), "В архиве")

    def test_student_cannot_open_a_card_at_all(self):
        """Даже свою: заметки репетитора ученику видеть незачем (§13 ТЗ)."""
        self.client.force_login(self.student)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, "Боится дробей", status_code=404)

    def test_student_cannot_rewrite_his_own_notes(self):
        self.client.force_login(self.student)
        response = self.client.post(self.url, {"my_notes": "Я молодец"})

        self.assertEqual(response.status_code, 404)
        self.student.student_profile.refresh_from_db()
        self.assertEqual(self.student.student_profile.my_notes, "Боится дробей")

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        self.assertRedirects(
            self.client.get(self.url), f"{reverse('login')}?next={self.url}"
        )

    def test_unknown_student_is_404(self):
        self.assertEqual(
            self.client.get(reverse("tutor_student", args=[999999])).status_code, 404
        )

    def test_the_tutor_is_not_a_student(self):
        """По номеру репетитора карточка не открывается: он не ученик."""
        url = reverse("tutor_student", args=[self.tutor.pk])
        self.assertEqual(self.client.get(url).status_code, 404)


class TemplateCommentTests(TestCase):
    """Комментарии в шаблонах не должны попадать на страницу.

    ``{# … #}`` в Django однострочный: перенос строки внутри него уже не
    комментарий, а обычный текст, и он показывается пользователю как есть.
    Многострочные пояснения пишутся через ``{% comment %}``.
    """

    def test_no_multiline_hash_comments(self):
        pattern = re.compile(r"\{#.*?#\}", re.S)
        leaking = [
            f"{path}: {match.group(0)[:40]}…"
            for path in Path(settings.BASE_DIR, "templates").rglob("*.html")
            for match in pattern.finditer(path.read_text(encoding="utf-8"))
            if "\n" in match.group(0)
        ]
        self.assertEqual(leaking, [])
