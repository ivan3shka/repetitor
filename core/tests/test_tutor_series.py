"""Серии занятий из кабинета репетитора: заведение, правка, остановка. §16 ТЗ.

Главное, что здесь проверяется, — перевод времени. Репетитор задаёт серию
своим временем, а в базе она лежит временем ученика, и между ними разница не
только в часах: поздний вечер у одного — это уже следующий день у другого
(§15 ТЗ).

Пояса берём настоящие, те же, что в остальных тестах расписания: Мадрид
UTC+2 летом, Москва UTC+3, Буэнос-Айрес UTC−3.
"""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.urls import reverse

from core import services
from core.choices import Duration, LessonStatus, Mode, NotificationKind, Weekday
from core.models import Lesson, LessonSeries, Notification
from core.tests.base import TestCase
from core.tests.factories import make_series, make_student, make_tutor

UTC = ZoneInfo("UTC")
MOSCOW = "Europe/Moscow"
MADRID = "Europe/Madrid"
BUENOS_AIRES = "America/Argentina/Buenos_Aires"

# Понедельник, полдень UTC — та же точка отсчёта, что в тестах расписания.
NOW = datetime(2026, 9, 7, 12, 0, tzinfo=UTC)
TUESDAYS = [date(2026, 9, 8), date(2026, 9, 15), date(2026, 9, 22), date(2026, 9, 29)]


def utc(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def series_fields(**kwargs):
    """POST для формы серии."""
    fields = {
        "weekday": kwargs.pop("weekday", Weekday.TUESDAY),
        "time_local": kwargs.pop("time_local", "17:00"),
        "duration_minutes": kwargs.pop("duration_minutes", Duration.SHORT),
        "mode": kwargs.pop("mode", Mode.ONLINE),
        "start": kwargs.pop("start", date(2026, 9, 7).isoformat()),
    }
    fields.update(kwargs)
    return fields


class CreateSeriesTests(TestCase):
    """create_series: завести договорённость и сразу построить по ней уроки."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone=MOSCOW)

    def test_tutor_time_is_stored_as_student_time(self):
        """Репетитор говорит «мои 10:00», в базе лежит 13:00 по Москве."""
        series, _ = services.create_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_tutor=time(10, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            active_from=date(2026, 9, 7),
            now=NOW,
        )

        self.assertEqual(series.time_local, time(13, 0))
        self.assertEqual(series.weekday, Weekday.TUESDAY)
        # А сам урок стоит ровно на том, что задал репетитор.
        self.assertEqual(
            list(Lesson.objects.values_list("starts_at_utc", flat=True))[0],
            utc(2026, 9, 8, 10),
        )

    def test_lessons_are_built_at_once(self):
        """Ждать ночного extend_schedule не приходится: уроки есть сразу."""
        series, change = services.create_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_tutor=time(10, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            active_from=date(2026, 9, 7),
            now=NOW,
        )

        self.assertEqual(change.created, 4)
        self.assertEqual(len(change.appeared), 4)
        self.assertEqual(change.appeared[0], utc(2026, 9, 8, 10))
        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)), TUESDAYS
        )

    def test_late_evening_moves_the_weekday_for_a_student_in_the_east(self):
        """Вечер понедельника в Мадриде — это вторник в Москве.

        День недели в базе — день ученика: именно по нему ночная генерация
        раскладывает уроки по датам. Не перевести его значит поставить урок
        на неделю не туда.
        """
        self.tutor.timezone = MADRID
        self.tutor.save(update_fields=["timezone"])

        series, _ = services.create_series(
            self.student,
            weekday=Weekday.MONDAY,
            time_tutor=time(23, 30),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            active_from=date(2026, 9, 7),
            now=NOW,
        )

        self.assertEqual(series.weekday, Weekday.TUESDAY)
        self.assertEqual(series.time_local, time(0, 30))
        self.assertEqual(series.active_from, date(2026, 9, 8))
        self.assertEqual(
            list(Lesson.objects.values_list("starts_at_utc", flat=True))[0],
            utc(2026, 9, 7, 21, 30),
        )

    def test_early_morning_moves_the_weekday_back_for_a_student_in_the_west(self):
        """И наоборот: раннее утро вторника в Мадриде — ещё понедельник в Аргентине."""
        self.tutor.timezone = MADRID
        self.tutor.save(update_fields=["timezone"])
        student = make_student(email="oeste@test.local", timezone=BUENOS_AIRES)

        series, _ = services.create_series(
            student,
            weekday=Weekday.TUESDAY,
            time_tutor=time(2, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            active_from=date(2026, 9, 7),
            now=NOW,
        )

        self.assertEqual(series.weekday, Weekday.MONDAY)
        self.assertEqual(series.time_local, time(21, 0))
        self.assertEqual(series.active_from, date(2026, 9, 7))


class UpdateSeriesTests(TestCase):
    """update_series: правка с указанной даты вперёд, история не страдает."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone=MOSCOW)
        self.series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(13, 0),  # 10:00 у репетитора
            active_from=date(2026, 9, 1),
        )
        services.extend_schedule(now=NOW)

    def starts(self):
        return list(
            Lesson.objects.order_by("starts_at_utc").values_list(
                "starts_at_utc", flat=True
            )
        )

    def test_new_time_applies_from_the_given_date(self):
        change = services.update_series(
            self.series,
            weekday=Weekday.TUESDAY,
            time_tutor=time(18, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            from_date=TUESDAYS[2],
            now=NOW,
        )

        self.assertEqual(
            self.starts(),
            [
                utc(2026, 9, 8, 10),  # до даты правки — как было
                utc(2026, 9, 15, 10),
                utc(2026, 9, 22, 18),
                utc(2026, 9, 29, 18),
            ],
        )
        self.assertEqual(len(change.moved), 2)
        self.assertEqual(change.moved[0], (utc(2026, 9, 22, 10), utc(2026, 9, 22, 18)))

    def test_weekday_change_shows_what_left_and_what_appeared(self):
        change = services.update_series(
            self.series,
            weekday=Weekday.THURSDAY,
            time_tutor=time(10, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            from_date=date(2026, 9, 7),
            now=NOW,
        )

        self.assertEqual((change.created, change.deleted), (4, 4))
        self.assertEqual(change.gone[0], utc(2026, 9, 8, 10))
        self.assertEqual(change.appeared[0], utc(2026, 9, 10, 10))
        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)),
            [date(2026, 9, 10), date(2026, 9, 17), date(2026, 9, 24), date(2026, 10, 1)],
        )

    def test_history_is_never_touched(self):
        """Проведённый урок правка серии не трогает ни при каких условиях."""
        done = Lesson.objects.order_by("starts_at_utc").first()
        done.status = LessonStatus.DONE
        done.save(update_fields=["status"])

        services.update_series(
            self.series,
            weekday=Weekday.THURSDAY,
            time_tutor=time(18, 0),
            duration_minutes=Duration.LONG,
            mode=Mode.OFFLINE,
            from_date=date(2026, 9, 7),
            now=NOW,
        )

        done.refresh_from_db()
        self.assertEqual(done.status, LessonStatus.DONE)
        self.assertEqual(done.starts_at_utc, utc(2026, 9, 8, 10))
        self.assertEqual(done.duration_minutes, Duration.SHORT)

    def test_series_start_does_not_move_forward(self):
        """«Действует с» остаётся прежним: серия шла и до правки."""
        services.update_series(
            self.series,
            weekday=Weekday.TUESDAY,
            time_tutor=time(18, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            from_date=TUESDAYS[2],
            now=NOW,
        )

        self.series.refresh_from_db()
        self.assertEqual(self.series.active_from, date(2026, 9, 1))

    def test_duration_change_is_not_reported_as_a_move(self):
        """Урок остался на месте — писать «переехал с 10:00 на 10:00» незачем."""
        change = services.update_series(
            self.series,
            weekday=Weekday.TUESDAY,
            time_tutor=time(10, 0),
            duration_minutes=Duration.LONG,
            mode=Mode.ONLINE,
            from_date=date(2026, 9, 7),
            now=NOW,
        )

        self.assertEqual(change.updated, 4)
        self.assertEqual(change.moved, ())
        self.assertEqual(
            set(Lesson.objects.values_list("duration_minutes", flat=True)),
            {Duration.LONG},
        )


class StopSeriesTests(TestCase):
    """stop_series: ученик закончил заниматься."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone=MOSCOW)
        self.series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(13, 0),
            active_from=date(2026, 9, 1),
        )
        services.extend_schedule(now=NOW)

    def test_future_lessons_leave_the_schedule(self):
        change = services.stop_series(self.series, now=NOW)

        self.series.refresh_from_db()
        self.assertFalse(self.series.is_active)
        self.assertEqual(self.series.active_until, date(2026, 9, 7))
        self.assertEqual(change.deleted, 4)
        self.assertEqual(len(change.gone), 4)
        self.assertEqual(Lesson.objects.filter(status=LessonStatus.PLANNED).count(), 0)

    def test_past_lessons_stay(self):
        """История остаётся: по ней видно, что человек занимался."""
        done = Lesson.objects.order_by("starts_at_utc").first()
        done.status = LessonStatus.DONE
        done.save(update_fields=["status"])

        services.stop_series(self.series, now=NOW)

        done.refresh_from_db()
        self.assertEqual(done.status, LessonStatus.DONE)
        self.assertEqual(done.series_id, self.series.pk)

    def test_stopped_series_is_not_rebuilt_at_night(self):
        services.stop_series(self.series, now=NOW)
        services.extend_schedule(now=NOW)

        self.assertEqual(Lesson.objects.count(), 0)


class SeriesTutorWhenTests(TestCase):
    """series_tutor_when: как серия выглядит в календаре репетитора."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone=MADRID)
        self.student = make_student(timezone=MOSCOW)

    def test_student_time_comes_back_as_tutor_time(self):
        series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(0, 30),
            active_from=date(2026, 9, 1),
        )

        when = services.series_tutor_when(series, now=NOW)

        self.assertEqual(when.weekday, Weekday.MONDAY)
        self.assertEqual(when.time_local, time(23, 30))


class SeriesPagesTests(TestCase):
    """Страницы серий в кабинете репетитора."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone=MOSCOW)
        self.client.force_login(self.tutor)

    def test_student_cannot_reach_series_pages(self):
        """Кабинет репетитора ученику отдаёт 404 — знать о нём незачем (§13 ТЗ)."""
        series = make_series(self.student, active_from=date(2026, 9, 1))
        self.client.force_login(self.student)

        for url in (
            reverse("tutor_series_new"),
            reverse("tutor_series", args=[series.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.post(reverse("tutor_series_stop", args=[series.pk])).status_code,
            404,
        )

    def test_new_series_form_opens_with_the_student_from_the_address(self):
        response = self.client.get(
            f"{reverse('tutor_series_new')}?student={self.student.pk}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].initial["student"].pk, self.student.pk
        )

    def test_series_is_created_from_the_cabinet(self):
        response = self.client.post(
            reverse("tutor_series_new"),
            series_fields(student=self.student.pk, weekday=Weekday.TUESDAY),
        )

        self.assertRedirects(
            response, reverse("tutor_student", args=[self.student.pk])
        )
        series = LessonSeries.objects.get()
        self.assertEqual(series.student_id, self.student.pk)
        self.assertEqual(series.time_local, time(20, 0))  # 17:00 UTC у репетитора
        self.assertTrue(Lesson.objects.exists())

    def test_card_shows_what_was_built(self):
        """После сохранения в карточке видно, какие уроки построились."""
        self.client.post(
            reverse("tutor_series_new"), series_fields(student=self.student.pk)
        )

        response = self.client.get(reverse("tutor_student", args=[self.student.pk]))

        change = response.context["change"]
        self.assertEqual(change["appeared_total"], Lesson.objects.count())
        self.assertEqual(len(change["appeared"]), Lesson.objects.count())
        self.assertContains(response, "Что стало с уроками")

    def test_change_is_shown_only_once(self):
        self.client.post(
            reverse("tutor_series_new"), series_fields(student=self.student.pk)
        )
        self.client.get(reverse("tutor_student", args=[self.student.pk]))

        response = self.client.get(reverse("tutor_student", args=[self.student.pk]))

        self.assertIsNone(response.context["change"])

    def test_edit_form_shows_tutor_time(self):
        series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(20, 0),
            active_from=date(2026, 9, 1),
        )

        response = self.client.get(reverse("tutor_series", args=[series.pk]))

        initial = response.context["form"].initial
        self.assertEqual(initial["time_local"], time(17, 0))
        self.assertEqual(initial["weekday"], Weekday.TUESDAY)
        # Ученика у правки не спрашивают: серия принадлежит человеку.
        self.assertNotIn("student", response.context["form"].fields)

    def test_new_series_offers_only_academic_hours(self):
        page = self.client.get(reverse("tutor_series_new"))
        self.assertContains(page, '<option value="45" selected>')
        self.assertContains(page, '<option value="90">')
        self.assertNotContains(page, '<option value="60"')

    def test_old_hour_long_series_keeps_its_length_in_the_form(self):
        """Правка времени не должна заодно укоротить старую договорённость."""
        series = make_series(self.student, duration_minutes=Duration.OLD_HOUR)
        page = self.client.get(reverse("tutor_series", args=[series.pk]))
        self.assertContains(page, '<option value="60" selected>')

    def test_edit_applies_the_change(self):
        series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(20, 0),
            active_from=date(2026, 9, 1),
        )
        services.extend_schedule()

        response = self.client.post(
            reverse("tutor_series", args=[series.pk]),
            series_fields(weekday=Weekday.WEDNESDAY, time_local="18:00"),
        )

        self.assertRedirects(
            response, reverse("tutor_student", args=[self.student.pk])
        )
        series.refresh_from_db()
        self.assertEqual(series.weekday, Weekday.WEDNESDAY)
        self.assertEqual(series.time_local, time(21, 0))

    def test_stop_needs_post(self):
        """GET серию не останавливает: правка убирает уроки из расписания."""
        series = make_series(self.student, active_from=date(2026, 9, 1))

        self.assertEqual(
            self.client.get(reverse("tutor_series_stop", args=[series.pk])).status_code,
            405,
        )
        series.refresh_from_db()
        self.assertTrue(series.is_active)

    def test_stop_from_the_cabinet(self):
        series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(20, 0),
            active_from=date(2026, 9, 1),
        )
        services.extend_schedule()

        response = self.client.post(reverse("tutor_series_stop", args=[series.pk]))

        self.assertRedirects(
            response, reverse("tutor_student", args=[self.student.pk])
        )
        series.refresh_from_db()
        self.assertFalse(series.is_active)
        self.assertEqual(Lesson.objects.filter(status=LessonStatus.PLANNED).count(), 0)

    def test_card_lists_active_series(self):
        make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(20, 0),
            active_from=date(2026, 9, 1),
        )
        stopped = make_series(
            self.student,
            weekday=Weekday.FRIDAY,
            time_local=time(9, 0),
            active_from=date(2026, 9, 1),
            is_active=False,
        )

        response = self.client.get(reverse("tutor_student", args=[self.student.pk]))

        series = response.context["card"].series
        self.assertEqual([item.weekday for item in series], [Weekday.TUESDAY])
        self.assertNotContains(response, reverse("tutor_series", args=[stopped.pk]))

    def test_missing_series_is_404(self):
        self.assertEqual(
            self.client.get(reverse("tutor_series", args=[9999])).status_code, 404
        )


class SeriesNotificationTests(TestCase):
    """Ученику уходит одно уведомление на всю правку серии. §10 ТЗ.

    Правка серии двигает сразу все будущие уроки. Молчать нельзя — о них
    договаривались, — но и письмо на каждый урок это не повод.
    """

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone=MOSCOW)
        self.series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(13, 0),
            active_from=date(2026, 9, 1),
        )
        services.extend_schedule(now=NOW)

    def notifications(self):
        return Notification.objects.filter(user=self.student)

    def test_stop_sends_one_notification_for_four_lessons(self):
        change = services.stop_series(self.series, now=NOW)

        self.assertEqual(change.deleted, 4)
        notification = self.notifications().get()
        self.assertEqual(notification.kind, NotificationKind.SCHEDULE_CHANGED)
        self.assertIn("Расписание изменилось", notification.text)
        self.assertIn("Убрано занятий: 4.", notification.text)

    def test_weekday_change_sends_one_notification(self):
        services.update_series(
            self.series,
            weekday=Weekday.THURSDAY,
            time_tutor=time(10, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            from_date=date(2026, 9, 7),
            now=NOW,
        )

        notification = self.notifications().get()
        self.assertIn("Убрано занятий: 4.", notification.text)
        self.assertIn("Добавлено: 4.", notification.text)

    def test_notification_leads_to_the_schedule(self):
        services.stop_series(self.series, now=NOW)

        self.assertEqual(
            self.notifications().get().link, reverse("schedule")
        )

    def test_time_change_is_reported_as_a_move(self):
        services.update_series(
            self.series,
            weekday=Weekday.TUESDAY,
            time_tutor=time(18, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            from_date=date(2026, 9, 7),
            now=NOW,
        )

        self.assertIn("Перенесено: 4.", self.notifications().get().text)

    def test_nothing_changed_means_no_notification(self):
        """Пересборка без правки молчит: сообщать не о чем."""
        services.apply_series_change(self.series, now=NOW)

        self.assertFalse(self.notifications().exists())

    def test_two_changes_send_two_notifications(self):
        """Ключ у уведомления разовый: вторая правка не глотается как дубль."""
        services.update_series(
            self.series,
            weekday=Weekday.THURSDAY,
            time_tutor=time(10, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            from_date=date(2026, 9, 7),
            now=NOW,
        )
        services.stop_series(self.series, now=NOW)

        self.assertEqual(self.notifications().count(), 2)

    def test_new_series_is_announced_too(self):
        """Уроки, которых не было, — это тоже изменение расписания."""
        other = make_student(email="novy@test.local", timezone=MOSCOW)

        services.create_series(
            other,
            weekday=Weekday.MONDAY,
            time_tutor=time(10, 0),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            active_from=date(2026, 9, 7),
            now=NOW,
        )

        notification = Notification.objects.get(user=other)
        self.assertIn("Добавлено:", notification.text)

    def test_nightly_task_says_nothing(self):
        """Ночная достройка — не правка: ученику о ней сообщать нечего."""
        services.extend_schedule(now=NOW, weeks=8)

        self.assertFalse(self.notifications().exists())
