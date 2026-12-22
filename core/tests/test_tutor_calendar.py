"""Календарь репетитора: сетка недели и месяца, карточка урока. §16 ТЗ."""

from datetime import time, timedelta
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import (
    Duration,
    ExceptionType,
    LessonStatus,
    Mode,
    NotificationKind,
)
from core.models import Lesson, Notification
from core.tests.base import TestCase
from core.tests.factories import (
    make_availability,
    make_exception,
    make_hold,
    make_homework,
    make_lesson,
    make_student,
    make_tutor,
)

UTC = ZoneInfo("UTC")

# Формат поля «дата и время» в браузере. Тот же, что принимают формы.
AT = "%Y-%m-%dT%H:%M"


def at_hour(days, hour, minute=0):
    """Момент через столько-то дней, ровно в указанный час по UTC.

    Пояс репетитора в тестах — UTC, поэтому час по UTC и час в его календаре
    это одно и то же, и тесты не начинают падать по часам (§15 ТЗ).
    """
    return (timezone.now() + timedelta(days=days)).astimezone(UTC).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )


class CalendarAccessTests(TestCase):
    """Страницы урока — часть кабинета репетитора, и правило для них общее."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.lesson = make_lesson(self.student, starts_at_utc=at_hour(3, 12))

    def pages(self):
        return [
            reverse("tutor_calendar"),
            reverse("tutor_lesson_new"),
            reverse("tutor_lesson", args=[self.lesson.pk]),
            reverse("tutor_lesson_move", args=[self.lesson.pk]),
            reverse("tutor_lesson_cancel", args=[self.lesson.pk]),
        ]

    def test_anonymous_is_sent_to_login(self):
        for url in self.pages():
            with self.subTest(page=url):
                self.assertRedirects(
                    self.client.get(url), f"{reverse('login')}?next={url}"
                )

    def test_student_gets_404(self):
        """Своего урока ученик здесь тоже не увидит: это чужой раздел."""
        self.client.force_login(self.student)
        for url in self.pages():
            with self.subTest(page=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_unknown_lesson_is_404(self):
        self.client.force_login(self.tutor)
        self.assertEqual(
            self.client.get(reverse("tutor_lesson", args=[10 ** 6])).status_code, 404
        )


class CalendarWeekTests(TestCase):
    """Неделя по часам: уроки всех учеников, окна фоном, исключения."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student(full_name="Анна Соколова")
        self.client.force_login(self.tutor)

    def get_week(self, day=None):
        params = {"date": day.isoformat()} if day else {}
        response = self.client.get(reverse("tutor_calendar"), params)
        self.assertEqual(response.status_code, 200)
        return response

    def test_lesson_of_any_student_is_on_the_grid(self):
        starts_at = at_hour(2, 15)
        lesson = make_lesson(self.student, starts_at_utc=starts_at)
        response = self.get_week(starts_at.date())
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, reverse("tutor_lesson", args=[lesson.pk]))

    def test_moved_lesson_is_not_drawn_twice(self):
        """На месте перенесённого урока стоит новый — двух плашек быть не должно."""
        starts_at = at_hour(2, 15)
        make_lesson(self.student, starts_at_utc=starts_at, status=LessonStatus.MOVED)
        week = services.tutor_calendar_week(starts_at.date())
        self.assertEqual(
            [item.lesson for day in week.days for item in day.lessons], []
        )

    def test_percentages_are_written_with_a_dot(self):
        """Дробь в вёрстке — только с точкой.

        По русской локали «10.7143» напечаталось бы как «10,7143», и CSS
        выбросил бы правило целиком: плашка уехала бы в угол сетки.
        """
        starts_at = at_hour(2, 9).replace(minute=30)
        make_lesson(self.student, starts_at_utc=starts_at)
        response = self.get_week(starts_at.date())
        # Сетка идёт с 8:00 до 22:00 — это 840 минут; урок начинается на
        # 90-й минуте от верха.
        self.assertContains(response, "top: 10.7143%")

    def test_grid_grows_for_a_lesson_outside_usual_hours(self):
        """Ночной урок сетку раздвигает, а не прячется за её краем."""
        starts_at = at_hour(2, 6)
        make_lesson(self.student, starts_at_utc=starts_at)
        week = services.tutor_calendar_week(starts_at.date())
        self.assertEqual(week.hours[0], 6)

    def test_window_is_drawn_as_background(self):
        day = at_hour(2, 12).date()
        make_availability(
            weekday=day.weekday(), time_from=time(10, 0), time_to=time(14, 0)
        )
        week = services.tutor_calendar_week(day)
        windows = [w for d in week.days if d.date == day for w in d.windows]
        self.assertEqual(len(windows), 1)
        # 10:00 — это 120-я минута сетки, идущей с 8:00; окно длиной 4 часа.
        self.assertEqual(windows[0].box.top, "14.2857")
        self.assertEqual(windows[0].box.height, "28.5714")
        self.assertFalse(windows[0].is_extra)

    def test_extra_window_is_marked_apart(self):
        day = at_hour(2, 12).date()
        make_exception(
            day,
            type=ExceptionType.EXTRA,
            time_from=time(18, 0),
            time_to=time(20, 0),
        )
        week = services.tutor_calendar_week(day)
        windows = [w for d in week.days if d.date == day for w in d.windows]
        self.assertEqual([w.is_extra for w in windows], [True])

    def test_closed_day_is_marked_and_has_no_windows(self):
        day = at_hour(2, 12).date()
        make_availability(
            weekday=day.weekday(), time_from=time(10, 0), time_to=time(14, 0)
        )
        make_exception(day, type=ExceptionType.CLOSED)
        week = services.tutor_calendar_week(day)
        closed = [d for d in week.days if d.date == day][0]
        self.assertTrue(closed.is_closed)
        self.assertEqual(closed.windows, [])

    def test_empty_cells_lead_to_a_new_lesson_at_that_time(self):
        day = at_hour(2, 12).date()
        week = services.tutor_calendar_week(day)
        cells = [d for d in week.days if d.date == day][0].cells
        # С 8:00 до 22:00 по получасу — 28 клеток, первая ведёт на 8:00.
        self.assertEqual(len(cells), 28)
        self.assertEqual(cells[0].at, f"{day.isoformat()}T08:00")
        self.assertEqual(cells[1].at, f"{day.isoformat()}T08:30")

    def test_broken_date_in_url_means_this_week(self):
        response = self.client.get(reverse("tutor_calendar"), {"date": "позавчера"})
        self.assertEqual(response.status_code, 200)
        today = timezone.now().astimezone(UTC).date()
        self.assertEqual(
            response.context["week"].monday, today - timedelta(days=today.weekday())
        )


class CalendarMonthTests(TestCase):
    """Месяц: точки-индикаторы и переход в неделю."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.client.force_login(self.tutor)

    def test_day_with_lessons_gets_dots(self):
        starts_at = at_hour(2, 15)
        make_lesson(self.student, starts_at_utc=starts_at)
        month = services.tutor_calendar_month(starts_at.date())
        days = {day.date: day for week in month.weeks for day in week}
        self.assertEqual(len(days[starts_at.date()].lessons), 1)

    def test_grid_is_whole_weeks_and_marks_other_months(self):
        month = services.tutor_calendar_month(timezone.now().date().replace(day=1))
        self.assertTrue(all(len(week) == 7 for week in month.weeks))
        self.assertEqual(month.weeks[0][0].date.weekday(), 0)
        self.assertEqual(month.weeks[-1][-1].date.weekday(), 6)

    def test_month_page_links_days_into_the_week(self):
        starts_at = at_hour(2, 15)
        make_lesson(self.student, starts_at_utc=starts_at)
        response = self.client.get(
            reverse("tutor_calendar"),
            {"view": "month", "date": starts_at.date().isoformat()},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f"{reverse('tutor_calendar')}?date={starts_at.date().isoformat()}",
        )


class LessonCardTests(TestCase):
    """Карточка урока: что показывает и что с ней можно сделать."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student(full_name="Анна Соколова")
        self.lesson = make_lesson(self.student, starts_at_utc=at_hour(3, 12))
        self.client.force_login(self.tutor)
        self.url = reverse("tutor_lesson", args=[self.lesson.pk])

    def test_card_shows_student_and_homework(self):
        make_homework(self.student, lesson=self.lesson, text="Параграф 12")
        response = self.client.get(self.url)
        self.assertContains(response, "Анна Соколова")
        self.assertContains(response, "Параграф 12")

    def test_notes_are_saved_and_hidden_from_student(self):
        self.client.post(self.url, {"tutor_notes": "  Путается в дробях  "})
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.tutor_notes, "Путается в дробях")
        # У ученика своя карточка того же урока, и заметок в ней нет (§3 ТЗ).
        self.client.force_login(self.student)
        response = self.client.get(reverse("lesson", args=[self.lesson.pk]))
        self.assertNotContains(response, "Путается в дробях")

    def test_done_button_marks_the_lesson(self):
        self.lesson.starts_at_utc = timezone.now() - timedelta(hours=1)
        self.lesson.save()
        self.client.post(reverse("tutor_lesson_done", args=[self.lesson.pk]))
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.DONE)

    def test_pending_request_is_visible_on_the_card(self):
        """Запрос ученика решается на «Сегодня», но знать о нём здесь надо."""
        make_hold(self.lesson, at_hour(4, 12), student_comment="Уезжаю")
        response = self.client.get(self.url)
        self.assertContains(response, "Уезжаю")


class LessonMoveTests(TestCase):
    """Перенос урока решением репетитора. §16 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.lesson = make_lesson(self.student, starts_at_utc=at_hour(3, 12))
        self.client.force_login(self.tutor)
        self.url = reverse("tutor_lesson_move", args=[self.lesson.pk])

    def move_to(self, moment):
        return self.client.post(self.url, {"starts_at": moment.strftime(AT)})

    def test_lesson_moves_and_student_is_notified(self):
        wanted = at_hour(4, 16)
        self.move_to(wanted)

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.MOVED)
        moved = Lesson.objects.get(status=LessonStatus.PLANNED)
        self.assertEqual(moved.starts_at_utc, wanted)
        self.assertEqual(moved.duration_minutes, self.lesson.duration_minutes)
        self.assertTrue(
            Notification.objects.filter(
                user=self.student, kind=NotificationKind.LESSON_MOVED
            ).exists()
        )

    def test_homework_moves_with_the_lesson(self):
        homework = make_homework(self.student, lesson=self.lesson)
        self.move_to(at_hour(4, 16))
        homework.refresh_from_db()
        self.assertNotEqual(homework.lesson_id, self.lesson.pk)

    def test_busy_time_is_refused(self):
        busy = at_hour(4, 16)
        other = make_student(email="boris@test.local")
        make_lesson(other, starts_at_utc=busy)

        response = self.move_to(busy)

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)
        self.assertContains(response, "уже стоит другой урок")

    def test_past_is_refused(self):
        response = self.move_to(timezone.now() - timedelta(days=1))
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)
        self.assertContains(response, "уже прошло")

    def test_cancelled_lesson_is_not_moved(self):
        self.lesson.status = LessonStatus.CANCELLED
        self.lesson.save(update_fields=["status"])
        response = self.move_to(at_hour(4, 16))
        self.assertContains(response, "уже нет в расписании")


class LessonCancelTests(TestCase):
    """Отмена урока репетитором: сначала вопрос, потом отмена."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.lesson = make_lesson(self.student, starts_at_utc=at_hour(3, 12))
        self.client.force_login(self.tutor)
        self.url = reverse("tutor_lesson_cancel", args=[self.lesson.pk])

    def test_get_only_asks(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Точно отменить урок?")
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)

    def test_post_without_confirm_changes_nothing(self):
        self.client.post(self.url, {"comment": "заболел"})
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)

    def test_confirmed_cancel_notifies_the_student(self):
        self.client.post(self.url, {"comment": "Заболел", "confirm": "yes"})
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.CANCELLED)
        self.assertEqual(self.lesson.cancel_reason, "Заболел")
        notification = Notification.objects.get(
            user=self.student, kind=NotificationKind.LESSON_CANCELLED
        )
        self.assertIn("Заболел", notification.text)


class LessonCreateTests(TestCase):
    """Новый урок по клику на пустое место в календаре. §16 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.client.force_login(self.tutor)
        self.url = reverse("tutor_lesson_new")

    def post_at(self, moment, **extra):
        data = {
            "student": self.student.pk,
            "starts_at": moment.strftime(AT),
            "duration_minutes": Duration.SHORT,
            "mode": Mode.ONLINE,
        }
        data.update(extra)
        return self.client.post(self.url, data)

    def test_lesson_is_created(self):
        wanted = at_hour(3, 17)
        self.post_at(wanted, location="Кафе на углу")

        lesson = Lesson.objects.get()
        self.assertEqual(lesson.student, self.student)
        self.assertEqual(lesson.starts_at_utc, wanted)
        self.assertEqual(lesson.location_override, "Кафе на углу")
        self.assertEqual(lesson.status, LessonStatus.PLANNED)
        # Серии у разового урока нет: ночная генерация его не касается (§5 ТЗ).
        self.assertIsNone(lesson.series)

    def test_time_from_the_url_is_prefilled(self):
        at = at_hour(3, 17).strftime(AT)
        response = self.client.get(self.url, {"at": at})
        self.assertContains(response, f'value="{at}"')

    def test_busy_time_is_refused(self):
        busy = at_hour(3, 17)
        make_lesson(make_student(email="boris@test.local"), starts_at_utc=busy)

        response = self.post_at(busy)

        self.assertEqual(Lesson.objects.filter(student=self.student).count(), 0)
        self.assertContains(response, "уже стоит другой урок")

    def test_held_slot_is_refused(self):
        """Слот под запросом на перенос занят: два урока на одно время не ставим."""
        other = make_student(email="boris@test.local")
        lesson = make_lesson(other, starts_at_utc=at_hour(5, 12))
        wanted = at_hour(3, 17)
        make_hold(lesson, wanted)

        response = self.post_at(wanted)

        self.assertEqual(Lesson.objects.filter(student=self.student).count(), 0)
        self.assertContains(response, "уже стоит другой урок")

    def test_past_is_refused(self):
        response = self.post_at(timezone.now() - timedelta(days=1))
        self.assertEqual(Lesson.objects.count(), 0)
        self.assertContains(response, "уже прошло")

    def test_archived_student_is_not_offered(self):
        archived = make_student(email="old@test.local", is_archived=True)
        response = self.post_at(at_hour(3, 17), student=archived.pk)
        self.assertEqual(Lesson.objects.count(), 0)
        self.assertEqual(response.status_code, 200)
