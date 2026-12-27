"""Кабинет, часть про расписание: главная, список недель, карточка урока.

Время в базе — UTC, на экране — пояс ученика. Поэтому почти в каждом тесте
урок ставится на круглый час по UTC, а проверяется другое число: именно так
видно, что перевод действительно происходит.
"""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import LessonStatus, Mode
from core.models import Homework
from core.tests.base import TestCase
from core.tests.factories import make_lesson, make_student

UTC = ZoneInfo("UTC")
MOSCOW = "Europe/Moscow"  # UTC+3
BUENOS_AIRES = "America/Argentina/Buenos_Aires"  # UTC−3


def in_days(days, hour):
    """Момент через столько-то дней, ровно в указанный час по UTC."""
    return (timezone.now() + timedelta(days=days)).astimezone(UTC).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )


def utc_monday():
    """Полночь понедельника текущей недели по UTC.

    Точка отсчёта для тестов про недели: без неё «через семь дней» попадает
    то в одну неделю, то в соседнюю, в зависимости от дня запуска.
    """
    now = timezone.now().astimezone(UTC)
    return (now - timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


class ScheduleSelectorsTests(TestCase):
    """Выборки из services: что попадает в списки, а что нет."""

    def setUp(self):
        super().setUp()
        self.student = make_student(timezone=BUENOS_AIRES)

    def test_upcoming_holds_only_planned_lessons_ahead(self):
        planned = make_lesson(self.student, starts_at_utc=in_days(2, 12))
        make_lesson(
            self.student, starts_at_utc=in_days(3, 12), status=LessonStatus.CANCELLED
        )
        make_lesson(self.student, starts_at_utc=in_days(-2, 12))

        self.assertEqual(list(services.upcoming_lessons(self.student)), [planned])
        self.assertEqual(services.next_lesson(self.student), planned)

    def test_next_lesson_is_the_nearest_one(self):
        make_lesson(self.student, starts_at_utc=in_days(9, 12))
        nearest = make_lesson(self.student, starts_at_utc=in_days(1, 12))
        self.assertEqual(services.next_lesson(self.student), nearest)

    def test_nothing_ahead_gives_none(self):
        self.assertIsNone(services.next_lesson(self.student))

    def test_someone_elses_lesson_never_shows_up(self):
        other = make_student(email="boris@test.local", timezone=MOSCOW)
        make_lesson(other, starts_at_utc=in_days(2, 12))
        self.assertIsNone(services.next_lesson(self.student))
        self.assertEqual(services.schedule_weeks(self.student), [])

    def test_weeks_are_split_by_the_students_monday(self):
        monday = utc_monday()
        first = make_lesson(
            self.student, starts_at_utc=monday + timedelta(days=8, hours=12)
        )
        second = make_lesson(
            self.student, starts_at_utc=monday + timedelta(days=9, hours=12)
        )
        third = make_lesson(
            self.student, starts_at_utc=monday + timedelta(days=15, hours=12)
        )

        weeks = services.schedule_weeks(self.student)

        self.assertEqual([len(week.lessons) for week in weeks], [2, 1])
        self.assertEqual(weeks[0].lessons, [first, second])
        self.assertEqual(weeks[1].lessons, [third])
        self.assertEqual(weeks[0].monday.weekday(), 0)
        self.assertEqual((weeks[1].monday - weeks[0].monday).days, 7)

    def test_lesson_late_in_the_utc_day_stays_in_the_students_week(self):
        """23:00 в воскресенье по UTC — это ещё воскресенье в Буэнос-Айресе."""
        monday = utc_monday()
        sunday_night = monday + timedelta(days=13, hours=23)  # воскресенье, 23:00 UTC
        make_lesson(self.student, starts_at_utc=sunday_night)

        week = services.schedule_weeks(self.student)[0]

        local_date = sunday_night.astimezone(ZoneInfo(BUENOS_AIRES)).date()
        self.assertEqual(local_date.weekday(), 6)  # всё ещё воскресенье
        self.assertEqual(week.monday, local_date - timedelta(days=6))

    def test_horizon_is_four_weeks(self):
        make_lesson(self.student, starts_at_utc=in_days(29, 12))
        self.assertEqual(services.schedule_weeks(self.student), [])

    def test_past_lessons_are_newest_first_without_moved(self):
        older = make_lesson(
            self.student, starts_at_utc=in_days(-9, 12), status=LessonStatus.DONE
        )
        newer = make_lesson(
            self.student, starts_at_utc=in_days(-2, 12), status=LessonStatus.DONE
        )
        make_lesson(
            self.student, starts_at_utc=in_days(-3, 12), status=LessonStatus.MOVED
        )
        make_lesson(self.student, starts_at_utc=in_days(2, 12))

        self.assertEqual(list(services.past_lessons(self.student)), [newer, older])

    def test_current_homework_drops_expired_deadlines(self):
        lesson = make_lesson(self.student, starts_at_utc=in_days(2, 12))
        actual = Homework.objects.create(
            lesson=lesson, text="Номера 1–5", due_at_utc=in_days(3, 12)
        )
        Homework.objects.create(
            lesson=lesson, text="Старое", due_at_utc=in_days(-1, 12)
        )

        self.assertEqual(list(services.current_homework(self.student)), [actual])


class LessonLocationTests(TestCase):
    """Куда идти или по какой ссылке подключаться."""

    def setUp(self):
        super().setUp()
        self.student = make_student(timezone=MOSCOW)
        self.profile = self.student.student_profile
        self.profile.meet_link = "https://meet.example.com/anna"
        self.profile.offline_note = "Кафе на Пушкинской"
        self.profile.save()

    def test_online_lesson_takes_the_link_from_the_profile(self):
        lesson = make_lesson(self.student, mode=Mode.ONLINE)
        self.assertEqual(services.lesson_location(lesson), self.profile.meet_link)

    def test_offline_lesson_takes_the_address(self):
        lesson = make_lesson(self.student, mode=Mode.OFFLINE)
        self.assertEqual(services.lesson_location(lesson), self.profile.offline_note)

    def test_override_wins_over_the_profile(self):
        lesson = make_lesson(
            self.student, mode=Mode.ONLINE, location_override="https://zoom.example/1"
        )
        self.assertEqual(services.lesson_location(lesson), "https://zoom.example/1")

    def test_student_without_profile_gets_empty_string(self):
        bare = make_student(email="boris@test.local", with_profile=False)
        self.assertEqual(services.lesson_location(make_lesson(bare)), "")


class CabinetHomeTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student(timezone=BUENOS_AIRES)
        self.client.force_login(self.student)

    def test_nearest_lesson_is_shown_in_the_students_timezone(self):
        make_lesson(self.student, starts_at_utc=in_days(2, 20))  # 20:00 UTC

        response = self.client.get(reverse("cabinet"))

        self.assertContains(response, "17:00")  # Буэнос-Айрес, UTC−3
        self.assertNotContains(response, "20:00")

    def test_the_same_lesson_looks_different_to_a_moscow_student(self):
        moscow = make_student(email="boris@test.local", timezone=MOSCOW)
        make_lesson(moscow, starts_at_utc=in_days(2, 20))
        self.client.force_login(moscow)

        response = self.client.get(reverse("cabinet"))

        self.assertContains(response, "23:00")  # Москва, UTC+3

    def test_connect_button_appears_for_an_online_lesson(self):
        profile = self.student.student_profile
        profile.meet_link = "https://meet.example.com/anna"
        profile.save()
        make_lesson(self.student, starts_at_utc=in_days(2, 12), mode=Mode.ONLINE)

        response = self.client.get(reverse("cabinet"))

        self.assertContains(response, "https://meet.example.com/anna")
        self.assertContains(response, "Подключиться")

    def test_homework_is_shown_with_its_deadline(self):
        lesson = make_lesson(self.student, starts_at_utc=in_days(2, 12))
        Homework.objects.create(
            lesson=lesson, text="Номера 12–18", due_at_utc=in_days(3, 15)
        )

        response = self.client.get(reverse("cabinet"))

        self.assertContains(response, "Номера 12–18")
        self.assertContains(response, "12:00")  # срок в поясе ученика

    def test_empty_states_are_drawn(self):
        response = self.client.get(reverse("cabinet"))
        self.assertContains(response, "Ближайших уроков пока нет")
        self.assertContains(response, "Пока ничего не задано")

    def test_foreign_lesson_and_homework_do_not_leak(self):
        other = make_student(email="boris@test.local", timezone=MOSCOW)
        lesson = make_lesson(other, starts_at_utc=in_days(1, 12))
        Homework.objects.create(
            lesson=lesson, text="Чужая домашка", due_at_utc=in_days(2, 12)
        )

        response = self.client.get(reverse("cabinet"))

        self.assertContains(response, "Ближайших уроков пока нет")
        self.assertNotContains(response, "Чужая домашка")


class SchedulePageTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student(timezone=BUENOS_AIRES)
        self.client.force_login(self.student)

    def test_anonymous_visitor_is_sent_to_login(self):
        self.client.logout()
        url = reverse("schedule")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_upcoming_lesson_links_to_its_card(self):
        lesson = make_lesson(self.student, starts_at_utc=in_days(2, 20))

        response = self.client.get(reverse("schedule"))

        self.assertContains(response, reverse("lesson", args=[lesson.pk]))
        self.assertContains(response, "17:00")

    def test_past_lessons_are_listed_below(self):
        past = make_lesson(
            self.student, starts_at_utc=in_days(-2, 12), status=LessonStatus.DONE
        )
        upcoming = make_lesson(self.student, starts_at_utc=in_days(2, 12))

        body = self.client.get(reverse("schedule")).content.decode()

        self.assertLess(
            body.index(reverse("lesson", args=[upcoming.pk])),
            body.index(reverse("lesson", args=[past.pk])),
        )
        self.assertIn("Прошедшие уроки", body)

    def test_only_three_past_lessons_are_shown_at_once(self):
        """Прошедшие — по три, остальное по кнопке (правка по итогам проверки)."""
        past = [
            make_lesson(
                self.student,
                starts_at_utc=in_days(-day, 12),
                status=LessonStatus.DONE,
            )
            for day in range(1, 6)
        ]

        body = self.client.get(reverse("schedule")).content.decode()

        for lesson in past[:3]:
            self.assertIn(reverse("lesson", args=[lesson.pk]), body)
        for lesson in past[3:]:
            self.assertNotIn(reverse("lesson", args=[lesson.pk]), body)
        self.assertIn("Показать ещё", body)

    def test_show_more_brings_the_next_three(self):
        past = [
            make_lesson(
                self.student,
                starts_at_utc=in_days(-day, 12),
                status=LessonStatus.DONE,
            )
            for day in range(1, 6)
        ]

        body = self.client.get(
            reverse("past_lessons"), {"offset": 3}
        ).content.decode()

        for lesson in past[3:]:
            self.assertIn(reverse("lesson", args=[lesson.pk]), body)
        self.assertNotIn(reverse("lesson", args=[past[0].pk]), body)
        # Дальше ничего нет — и кнопки тоже.
        self.assertNotIn("Показать ещё", body)

    def test_button_is_absent_while_everything_fits(self):
        make_lesson(self.student, starts_at_utc=in_days(-1, 12), status=LessonStatus.DONE)

        body = self.client.get(reverse("schedule")).content.decode()

        self.assertIn("Прошедшие уроки", body)
        self.assertNotIn("Показать ещё", body)

    def test_show_more_never_reaches_a_foreign_lesson(self):
        """Номер страницы в адресе своё сужение по владельцу не отменяет (§13 ТЗ)."""
        other = make_student(email="boris@test.local", timezone=MOSCOW)
        foreign = make_lesson(
            other, starts_at_utc=in_days(-1, 12), status=LessonStatus.DONE
        )

        response = self.client.get(reverse("past_lessons"), {"offset": 0})

        self.assertNotContains(response, reverse("lesson", args=[foreign.pk]))

    def test_broken_offset_does_not_break_the_page(self):
        make_lesson(self.student, starts_at_utc=in_days(-1, 12), status=LessonStatus.DONE)

        response = self.client.get(reverse("past_lessons"), {"offset": "вчера"})

        self.assertEqual(response.status_code, 200)

    def test_foreign_lessons_are_not_listed(self):
        other = make_student(email="boris@test.local", timezone=MOSCOW)
        foreign = make_lesson(other, starts_at_utc=in_days(2, 12))

        response = self.client.get(reverse("schedule"))

        self.assertNotContains(response, reverse("lesson", args=[foreign.pk]))
        self.assertContains(response, "уроков не назначено")


class LessonCardTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student(timezone=BUENOS_AIRES)
        self.client.force_login(self.student)

    def test_card_shows_time_mode_and_link(self):
        profile = self.student.student_profile
        profile.meet_link = "https://meet.example.com/anna"
        profile.save()
        lesson = make_lesson(
            self.student, starts_at_utc=in_days(2, 20), mode=Mode.ONLINE
        )

        response = self.client.get(reverse("lesson", args=[lesson.pk]))

        self.assertContains(response, "17:00")  # начало в поясе ученика
        self.assertContains(response, "17:45")  # конец: академический час
        self.assertContains(response, "Онлайн")
        self.assertContains(response, "https://meet.example.com/anna")

    def test_offline_card_shows_the_address_and_no_connect_button(self):
        profile = self.student.student_profile
        profile.offline_note = "Кафе на Пушкинской"
        profile.save()
        lesson = make_lesson(
            self.student, starts_at_utc=in_days(2, 12), mode=Mode.OFFLINE
        )

        response = self.client.get(reverse("lesson", args=[lesson.pk]))

        self.assertContains(response, "Кафе на Пушкинской")
        self.assertNotContains(response, "Подключиться")

    def test_card_shows_the_homework_of_this_lesson_only(self):
        lesson = make_lesson(self.student, starts_at_utc=in_days(2, 12))
        another = make_lesson(self.student, starts_at_utc=in_days(3, 12))
        Homework.objects.create(
            lesson=lesson, text="Номера 12–18", due_at_utc=in_days(3, 12)
        )
        Homework.objects.create(
            lesson=another, text="Другое задание", due_at_utc=in_days(4, 12)
        )

        response = self.client.get(reverse("lesson", args=[lesson.pk]))

        self.assertContains(response, "Номера 12–18")
        self.assertNotContains(response, "Другое задание")

    def test_foreign_lesson_gives_404(self):
        other = make_student(email="boris@test.local", timezone=MOSCOW)
        foreign = make_lesson(other, starts_at_utc=in_days(2, 12))

        response = self.client.get(reverse("lesson", args=[foreign.pk]))

        self.assertEqual(response.status_code, 404)
