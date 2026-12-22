"""Тесты логики расписания из §5 ТЗ: генерация уроков, свободные слоты,
изменение серии.

Время везде фиксированное и передаётся аргументом ``now``. Тесты не должны
зависеть от того, в какой момент их запустили: отсечку в 24 часа и границу
буфера иначе не проверить, а расписание — ровно то место, где такие проверки
и нужны.

Расклад поясов, который используется ниже:

* репетитор по умолчанию в UTC — чтобы в тестах, где пояс не главное,
  числа читались глазами;
* Europe/Moscow — UTC+3, America/Argentina/Buenos_Aires — UTC−3,
  перехода на летнее время нет ни там, ни там (§15 ТЗ).
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from core import services
from core.choices import (
    AvailabilityMode,
    Duration,
    ExceptionType,
    LessonStatus,
    Mode,
    NotificationKind,
    RequestStatus,
    Role,
    Weekday,
)
from core.models import Homework, Lesson, Notification
from core.tests.base import MediaTestCase, TestCase
from core.tests.factories import (
    make_availability,
    make_exception,
    make_hold,
    make_lesson,
    make_series,
    make_student,
    make_tutor,
    make_upload,
)

UTC = ZoneInfo("UTC")
MOSCOW = "Europe/Moscow"
BUENOS_AIRES = "America/Argentina/Buenos_Aires"

# Понедельник, полдень UTC. Точка отсчёта для всех тестов.
NOW = datetime(2026, 9, 7, 12, 0, tzinfo=UTC)

# Вторники, попадающие в четырёхнедельный горизонт от NOW.
TUESDAYS = [date(2026, 9, 8), date(2026, 9, 15), date(2026, 9, 22), date(2026, 9, 29)]

# Неделя, целиком лежащая дальше отсечки в 24 часа. В ней один вторник.
WEEK_FROM = date(2026, 9, 14)
WEEK_TO = date(2026, 9, 20)
TUESDAY = TUESDAYS[1]


def utc(year, month, day, hour, minute=0):
    """Короткая запись момента в UTC."""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


class ExtendScheduleTests(TestCase):
    """extend_schedule: ночная достройка уроков по сериям."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone=MOSCOW)

    def series(self, **kwargs):
        kwargs.setdefault("weekday", Weekday.TUESDAY)
        kwargs.setdefault("time_local", time(10, 0))
        kwargs.setdefault("active_from", date(2026, 9, 1))
        return make_series(kwargs.pop("student", self.student), **kwargs)

    def test_creates_lessons_for_four_weeks_ahead(self):
        self.series()

        created = services.extend_schedule(now=NOW)

        self.assertEqual(created, 4)
        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)), TUESDAYS
        )
        self.assertEqual(
            set(Lesson.objects.values_list("status", flat=True)),
            {LessonStatus.PLANNED},
        )

    def test_time_is_read_in_student_timezone(self):
        """10:00 у ученика в Москве — это 07:00 UTC."""
        self.series(time_local=time(10, 0))

        services.extend_schedule(now=NOW)

        self.assertEqual(Lesson.objects.first().starts_at_utc, utc(2026, 9, 8, 7))

    def test_same_local_time_in_different_timezones_gives_different_utc(self):
        """Одно и то же «10:00» у двух учеников — два разных момента."""
        other = make_student(email="other@test.local", timezone=BUENOS_AIRES)
        self.series(time_local=time(10, 0))
        self.series(student=other, time_local=time(10, 0))

        services.extend_schedule(now=NOW)

        moscow_lesson = Lesson.objects.get(student=self.student, series_date=TUESDAYS[0])
        buenos_lesson = Lesson.objects.get(student=other, series_date=TUESDAYS[0])
        self.assertEqual(moscow_lesson.starts_at_utc, utc(2026, 9, 8, 7))
        self.assertEqual(buenos_lesson.starts_at_utc, utc(2026, 9, 8, 13))

    def test_late_evening_lesson_crosses_midnight_forward(self):
        """22:00 в Буэнос-Айресе — это уже следующие сутки по UTC.

        series_date при этом остаётся местной датой ученика: он занимается
        во вторник вечером, а не в среду ночью.
        """
        student = make_student(email="ba@test.local", timezone=BUENOS_AIRES)
        self.series(student=student, time_local=time(22, 0))

        services.extend_schedule(now=NOW)

        lesson = Lesson.objects.get(series_date=TUESDAYS[0])
        self.assertEqual(lesson.starts_at_utc, utc(2026, 9, 9, 1))
        self.assertEqual(
            lesson.starts_at_utc.astimezone(ZoneInfo(BUENOS_AIRES)).date(), TUESDAYS[0]
        )

    def test_early_morning_lesson_crosses_midnight_backward(self):
        """01:00 в Москве — это ещё предыдущие сутки по UTC."""
        self.series(time_local=time(1, 0))

        services.extend_schedule(now=NOW)

        lesson = Lesson.objects.get(series_date=TUESDAYS[0])
        self.assertEqual(lesson.starts_at_utc, utc(2026, 9, 7, 22))
        self.assertEqual(
            lesson.starts_at_utc.astimezone(ZoneInfo(MOSCOW)).date(), TUESDAYS[0]
        )

    def test_second_run_creates_nothing(self):
        """Команда крутится каждую ночь и не должна плодить дубли."""
        self.series()
        services.extend_schedule(now=NOW)

        created = services.extend_schedule(now=NOW)

        self.assertEqual(created, 0)
        self.assertEqual(Lesson.objects.count(), 4)

    def test_cancelled_lesson_is_not_recreated(self):
        """Отменённый урок не воскресает: пара (серия, дата) уже отработана."""
        self.series()
        services.extend_schedule(now=NOW)
        lesson = Lesson.objects.get(series_date=TUESDAYS[1])
        lesson.status = LessonStatus.CANCELLED
        lesson.save()

        created = services.extend_schedule(now=NOW)

        self.assertEqual(created, 0)
        self.assertEqual(Lesson.objects.filter(series_date=TUESDAYS[1]).count(), 1)
        lesson.refresh_from_db()
        self.assertEqual(lesson.status, LessonStatus.CANCELLED)

    def test_moved_lesson_is_not_recreated(self):
        """Так же с перенесённым вручную — а он ещё и уехал на другой день.

        Отработанность дня видна по series_date, а не по времени начала:
        у перенесённого урока время уже чужое, но вторник он всё равно закрыл.
        """
        self.series()
        services.extend_schedule(now=NOW)
        Lesson.objects.filter(series_date=TUESDAYS[1]).update(
            status=LessonStatus.MOVED, starts_at_utc=utc(2026, 9, 17, 7)
        )

        created = services.extend_schedule(now=NOW)

        self.assertEqual(created, 0)
        self.assertEqual(Lesson.objects.filter(series_date=TUESDAYS[1]).count(), 1)
        self.assertEqual(Lesson.objects.count(), 4)

    def test_closed_day_is_skipped(self):
        """В день, когда репетитор не работает, урок не создаётся."""
        self.series()
        make_exception(TUESDAYS[1], type=ExceptionType.CLOSED)

        created = services.extend_schedule(now=NOW)

        self.assertEqual(created, 3)
        self.assertFalse(Lesson.objects.filter(series_date=TUESDAYS[1]).exists())

        # И на втором запуске тоже не появляется.
        services.extend_schedule(now=NOW)
        self.assertFalse(Lesson.objects.filter(series_date=TUESDAYS[1]).exists())

    def test_inactive_series_is_ignored(self):
        self.series(is_active=False)

        self.assertEqual(services.extend_schedule(now=NOW), 0)
        self.assertEqual(Lesson.objects.count(), 0)

    def test_active_from_cuts_the_beginning(self):
        self.series(active_from=date(2026, 9, 16))

        services.extend_schedule(now=NOW)

        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)), TUESDAYS[2:]
        )

    def test_active_until_cuts_the_end(self):
        self.series(active_until=date(2026, 9, 16))

        services.extend_schedule(now=NOW)

        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)), TUESDAYS[:2]
        )

    def test_past_lesson_is_not_created(self):
        """Сегодняшнее утро уже прошло — задним числом уроки не выдумываем."""
        # NOW — понедельник 12:00 UTC, то есть 15:00 в Москве.
        self.series(weekday=Weekday.MONDAY, time_local=time(9, 0))

        services.extend_schedule(now=NOW)

        self.assertNotIn(
            date(2026, 9, 7), list(Lesson.objects.values_list("series_date", flat=True))
        )
        self.assertEqual(Lesson.objects.first().series_date, date(2026, 9, 14))


class FreeSlotsTests(TestCase):
    """get_free_slots: семь шагов из §5 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone="UTC")

    def starts(self, **kwargs):
        """Время начала свободных слотов за неделю с одним вторником."""
        kwargs.setdefault("now", NOW)
        slots = services.get_free_slots(self.student, WEEK_FROM, WEEK_TO, **kwargs)
        return [slot.starts_at for slot in slots]

    def test_no_availability_means_no_slots(self):
        self.assertEqual(self.starts(), [])

    def test_window_is_sliced_by_half_hour(self):
        """Окно 10:00–12:00 под час занятий — три слота, последний в 11:00."""
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(12, 0))

        self.assertEqual(
            self.starts(duration_minutes=Duration.SHORT),
            [utc(2026, 9, 15, 10), utc(2026, 9, 15, 10, 30), utc(2026, 9, 15, 11)],
        )

    def test_slot_must_fit_the_window_entirely(self):
        """Полтора часа в то же окно помещаются только дважды."""
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(12, 0))

        self.assertEqual(
            self.starts(duration_minutes=Duration.LONG),
            [utc(2026, 9, 15, 10), utc(2026, 9, 15, 10, 30)],
        )

    def test_duration_defaults_to_the_students_series(self):
        """Длительность не передали — берём ту, по которой ученик занимается."""
        make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(10, 0),
            duration_minutes=Duration.LONG,
            active_from=date(2026, 9, 1),
        )
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(12, 0))

        self.assertEqual(len(self.starts()), 2)

    def test_slots_are_returned_in_student_timezone(self):
        """Окно репетитора в Буэнос-Айресе ученик из Москвы видит своим временем."""
        self.tutor.timezone = BUENOS_AIRES
        self.tutor.save(update_fields=["timezone"])
        self.student.timezone = MOSCOW
        self.student.save(update_fields=["timezone"])
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(11, 0))

        starts = self.starts(duration_minutes=Duration.SHORT)

        self.assertEqual(len(starts), 1)
        moscow = starts[0].astimezone(ZoneInfo(MOSCOW))
        self.assertEqual((moscow.date(), moscow.hour), (TUESDAY, 16))
        self.assertEqual(starts[0].astimezone(UTC), utc(2026, 9, 15, 13))

    def test_evening_window_crosses_midnight_into_the_next_local_day(self):
        """Вечер вторника в Буэнос-Айресе — это среда в Москве.

        Окна заданы в днях репетитора, а диапазон дат ученик выбирает в своих.
        Между ними целые сутки разницы, и слот обязан попасть в тот день,
        в который его увидит ученик.
        """
        self.tutor.timezone = BUENOS_AIRES
        self.tutor.save(update_fields=["timezone"])
        self.student.timezone = MOSCOW
        self.student.save(update_fields=["timezone"])
        make_availability(weekday=Weekday.TUESDAY, time_from=time(21, 0), time_to=time(22, 0))

        wednesday = date(2026, 9, 16)
        slots = services.get_free_slots(
            self.student, wednesday, wednesday, duration_minutes=Duration.SHORT, now=NOW
        )

        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0].starts_at.date(), wednesday)
        self.assertEqual(slots[0].starts_at.hour, 3)
        self.assertEqual(slots[0].starts_at.astimezone(UTC), utc(2026, 9, 16, 0))

        # Во вторник у ученика этого слота нет — он весь ушёл в среду.
        self.assertEqual(
            services.get_free_slots(
                self.student, TUESDAY, TUESDAY, duration_minutes=Duration.SHORT, now=NOW
            ),
            [],
        )

    def test_someone_elses_lesson_blocks_the_slot(self):
        """Чужие занятия ученику не показываются, но слот занимают."""
        other = make_student(email="other@test.local")
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(13, 0))
        make_lesson(other, starts_at_utc=utc(2026, 9, 15, 11), duration_minutes=Duration.SHORT)

        self.assertEqual(
            self.starts(duration_minutes=Duration.SHORT),
            [utc(2026, 9, 15, 10), utc(2026, 9, 15, 12)],
        )

    def test_own_lesson_blocks_the_slot_too(self):
        """В двух местах одновременно ученик тоже быть не может."""
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(13, 0))
        make_lesson(
            self.student, starts_at_utc=utc(2026, 9, 15, 11), duration_minutes=Duration.SHORT
        )

        self.assertEqual(
            self.starts(duration_minutes=Duration.SHORT),
            [utc(2026, 9, 15, 10), utc(2026, 9, 15, 12)],
        )

    def test_buffer_before_a_lesson_is_free_exactly_at_the_boundary(self):
        """Буфер до урока: слот, кончающийся ровно на границе, ещё свободен.

        Чужой урок 12:00–13:00, буфер до — полчаса, значит с 11:30 занято.
        Слот 10:30–11:30 кончается ровно в 11:30 — это можно.
        Слот 11:00–12:00 залезает в буфер — нельзя.
        """
        other = make_student(email="other@test.local")
        make_availability(
            weekday=Weekday.TUESDAY,
            time_from=time(10, 0),
            time_to=time(12, 0),
            buffer_before_minutes=30,
        )
        make_lesson(other, starts_at_utc=utc(2026, 9, 15, 12), duration_minutes=Duration.SHORT)

        self.assertEqual(
            self.starts(duration_minutes=Duration.SHORT),
            [utc(2026, 9, 15, 10), utc(2026, 9, 15, 10, 30)],
        )

    def test_buffer_after_a_lesson_is_free_exactly_at_the_boundary(self):
        """Буфер после урока: 10:00–11:00 плюс полчаса — свободно с 11:30."""
        other = make_student(email="other@test.local")
        make_availability(
            weekday=Weekday.TUESDAY,
            time_from=time(10, 0),
            time_to=time(13, 0),
            buffer_after_minutes=30,
        )
        make_lesson(other, starts_at_utc=utc(2026, 9, 15, 10), duration_minutes=Duration.SHORT)

        self.assertEqual(
            self.starts(duration_minutes=Duration.SHORT),
            [utc(2026, 9, 15, 11, 30), utc(2026, 9, 15, 12)],
        )

    def test_cancelled_and_done_lessons_do_not_block(self):
        """Слот занимают только planned."""
        other = make_student(email="other@test.local")
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(13, 0))
        make_lesson(
            other,
            starts_at_utc=utc(2026, 9, 15, 10),
            duration_minutes=Duration.SHORT,
            status=LessonStatus.CANCELLED,
        )
        make_lesson(
            other,
            starts_at_utc=utc(2026, 9, 15, 11),
            duration_minutes=Duration.SHORT,
            status=LessonStatus.DONE,
        )

        self.assertEqual(len(self.starts(duration_minutes=Duration.SHORT)), 5)

    def test_offline_window_is_hidden_from_an_online_student(self):
        make_availability(
            weekday=Weekday.TUESDAY,
            time_from=time(10, 0),
            time_to=time(11, 0),
            mode=AvailabilityMode.OFFLINE,
        )

        self.assertEqual(self.starts(mode=Mode.ONLINE), [])
        self.assertEqual(len(self.starts(mode=Mode.OFFLINE)), 1)

    def test_any_window_suits_both_modes(self):
        make_availability(
            weekday=Weekday.TUESDAY,
            time_from=time(10, 0),
            time_to=time(11, 0),
            mode=AvailabilityMode.ANY,
            location="Palermo, Calle Falsa 123",
        )

        for mode in (Mode.ONLINE, Mode.OFFLINE):
            slots = services.get_free_slots(
                self.student, WEEK_FROM, WEEK_TO, mode=mode, now=NOW
            )
            self.assertEqual(len(slots), 1)
            self.assertEqual(slots[0].mode, mode)
            self.assertEqual(slots[0].location, "Palermo, Calle Falsa 123")

    def test_mode_defaults_to_the_student_profile(self):
        profile = self.student.student_profile
        profile.default_mode = Mode.OFFLINE
        profile.save(update_fields=["default_mode"])
        make_availability(
            weekday=Weekday.TUESDAY,
            time_from=time(10, 0),
            time_to=time(11, 0),
            mode=AvailabilityMode.ONLINE,
        )

        self.assertEqual(self.starts(), [])

    def test_slots_closer_than_24_hours_are_hidden(self):
        """NOW — понедельник 12:00 UTC, значит записаться можно с 12:00 вторника."""
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(14, 0))

        starts = services.get_free_slots(
            self.student,
            date(2026, 9, 8),
            date(2026, 9, 8),
            duration_minutes=Duration.SHORT,
            now=NOW,
        )
        starts = [slot.starts_at for slot in starts]

        # Через 23 часа — нет, ровно через 24 и дальше — да.
        self.assertNotIn(utc(2026, 9, 8, 11), starts)
        self.assertEqual(
            starts, [utc(2026, 9, 8, 12), utc(2026, 9, 8, 12, 30), utc(2026, 9, 8, 13)]
        )

    def test_held_slot_is_hidden(self):
        """Слот, который держит чужой запрос на перенос, показывать нельзя."""
        other = make_student(email="other@test.local")
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(13, 0))
        # Сам урок стоит в другой день, занимает слот именно удержание.
        lesson = make_lesson(
            other, starts_at_utc=utc(2026, 9, 18, 10), duration_minutes=Duration.SHORT
        )
        make_hold(lesson, utc(2026, 9, 15, 11), hold_until=NOW + timedelta(hours=48))

        self.assertEqual(
            self.starts(duration_minutes=Duration.SHORT),
            [utc(2026, 9, 15, 10), utc(2026, 9, 15, 12)],
        )

    def test_expired_hold_does_not_block(self):
        other = make_student(email="other@test.local")
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(13, 0))
        lesson = make_lesson(
            other, starts_at_utc=utc(2026, 9, 18, 10), duration_minutes=Duration.SHORT
        )
        make_hold(lesson, utc(2026, 9, 15, 11), hold_until=NOW - timedelta(minutes=1))

        self.assertEqual(len(self.starts(duration_minutes=Duration.SHORT)), 5)

    def test_resolved_request_does_not_block(self):
        """Отклонённый запрос слот отпускает."""
        other = make_student(email="other@test.local")
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(13, 0))
        lesson = make_lesson(
            other, starts_at_utc=utc(2026, 9, 18, 10), duration_minutes=Duration.SHORT
        )
        make_hold(
            lesson,
            utc(2026, 9, 15, 11),
            hold_until=NOW + timedelta(hours=48),
            status=RequestStatus.REJECTED,
        )

        self.assertEqual(len(self.starts(duration_minutes=Duration.SHORT)), 5)

    def test_closed_exception_removes_the_whole_day(self):
        make_availability(weekday=Weekday.TUESDAY, time_from=time(10, 0), time_to=time(12, 0))
        make_exception(TUESDAY, type=ExceptionType.CLOSED)

        self.assertEqual(self.starts(duration_minutes=Duration.SHORT), [])

    def test_extra_exception_adds_a_window_on_an_empty_day(self):
        """В четверг обычной доступности нет, но на эту дату открыто окно."""
        thursday = date(2026, 9, 17)
        make_exception(
            thursday,
            type=ExceptionType.EXTRA,
            time_from=time(15, 0),
            time_to=time(16, 0),
        )

        self.assertEqual(
            self.starts(duration_minutes=Duration.SHORT), [utc(2026, 9, 17, 15)]
        )


class ApplySeriesChangeTests(MediaTestCase):
    """apply_series_change: изменение серии с указанной даты вперёд."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone=MOSCOW)
        self.series = make_series(
            self.student,
            weekday=Weekday.TUESDAY,
            time_local=time(10, 0),
            active_from=date(2026, 9, 1),
        )
        services.extend_schedule(now=NOW)

    def lesson_on(self, day):
        return Lesson.objects.get(series=self.series, series_date=day)

    def test_new_time_is_applied_to_future_lessons(self):
        self.series.time_local = time(18, 0)
        self.series.save(update_fields=["time_local"])

        result = services.apply_series_change(self.series, now=NOW)

        self.assertEqual(result.updated, 4)
        self.assertEqual(result.created, 0)
        self.assertEqual(result.deleted, 0)
        self.assertEqual(self.lesson_on(TUESDAYS[0]).starts_at_utc, utc(2026, 9, 8, 15))
        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)), TUESDAYS
        )

    def test_homework_survives_a_time_change(self):
        """Урок обновляется на месте, а не пересоздаётся — домашка на нём остаётся."""
        lesson = self.lesson_on(TUESDAYS[1])
        Homework.objects.create(lesson=lesson, text="Номера 12–18", due_at_utc=utc(2026, 9, 20, 12))
        self.series.time_local = time(18, 0)
        self.series.save(update_fields=["time_local"])

        services.apply_series_change(self.series, now=NOW)

        self.assertEqual(Homework.objects.count(), 1)
        self.assertEqual(Homework.objects.first().lesson_id, lesson.pk)

    def homework_on(self, day):
        homework = Homework.objects.create(
            lesson=self.lesson_on(day), text="№ 1–5", due_at_utc=utc(2026, 9, 20, 12)
        )
        services.save_attachments(
            homework, [make_upload()], uploaded_by=self.tutor
        )
        return homework

    def test_homework_moves_with_the_weekday(self):
        """Вторник стал четвергом — домашка переезжает на четверг той же недели."""
        homework = self.homework_on(TUESDAYS[1])
        self.series.weekday = Weekday.THURSDAY
        self.series.save(update_fields=["weekday"])

        services.apply_series_change(self.series, now=NOW)

        homework.refresh_from_db()
        self.assertEqual(homework.lesson.series_date, date(2026, 9, 17))
        self.assertEqual(homework.lesson.status, LessonStatus.PLANNED)
        self.assertEqual(homework.attachments.count(), 1, "файл с условием на месте")
        self.assertEqual(Lesson.objects.count(), 4, "старый вторник удалён")

    def test_homework_stays_on_a_cancelled_lesson_when_the_series_stops(self):
        """Переехать некуда — урок отменяется, домашка остаётся при нём."""
        homework = self.homework_on(TUESDAYS[1])
        make_hold(homework.lesson, utc(2026, 9, 16, 7))
        Notification.objects.all().delete()

        change = services.stop_series(self.series, now=NOW)

        homework.refresh_from_db()
        self.assertEqual(homework.lesson.status, LessonStatus.CANCELLED)
        self.assertEqual(homework.lesson.cancelled_by, Role.TUTOR)
        self.assertEqual(homework.attachments.count(), 1)
        self.assertEqual(Lesson.objects.count(), 1, "уроки без домашки удалены")
        self.assertEqual(change.deleted, 4)
        self.assertEqual(
            homework.lesson.reschedule_requests.get().status, RequestStatus.REJECTED
        )
        self.assertEqual(
            [item.kind for item in Notification.objects.filter(user=self.student)],
            [NotificationKind.SCHEDULE_CHANGED],
            "одно сообщение на всю правку",
        )

    def test_a_day_with_homework_can_come_back(self):
        """Выходной отменили — урок на этот день строится снова."""
        homework = self.homework_on(TUESDAYS[2])
        closed = make_exception(TUESDAYS[2], type=ExceptionType.CLOSED)
        services.apply_series_change(self.series, now=NOW)
        closed.delete()

        services.extend_schedule(now=NOW)

        self.assertEqual(self.lesson_on(TUESDAYS[2]).status, LessonStatus.PLANNED)
        self.assertTrue(Homework.objects.filter(pk=homework.pk).exists())

    def test_change_applies_only_from_the_given_date(self):
        """До указанной даты расписание остаётся прежним."""
        self.series.time_local = time(18, 0)
        self.series.save(update_fields=["time_local"])

        services.apply_series_change(self.series, from_date=TUESDAYS[2], now=NOW)

        self.assertEqual(self.lesson_on(TUESDAYS[0]).starts_at_utc, utc(2026, 9, 8, 7))
        self.assertEqual(self.lesson_on(TUESDAYS[1]).starts_at_utc, utc(2026, 9, 15, 7))
        self.assertEqual(self.lesson_on(TUESDAYS[2]).starts_at_utc, utc(2026, 9, 22, 15))

    def test_finished_and_cancelled_lessons_are_never_touched(self):
        """История сохраняется при любом изменении серии."""
        done = self.lesson_on(TUESDAYS[0])
        done.status = LessonStatus.DONE
        done.save(update_fields=["status"])
        cancelled = self.lesson_on(TUESDAYS[1])
        cancelled.status = LessonStatus.CANCELLED
        cancelled.save(update_fields=["status"])
        moved = self.lesson_on(TUESDAYS[2])
        moved.status = LessonStatus.MOVED
        moved.save(update_fields=["status"])

        self.series.weekday = Weekday.THURSDAY
        self.series.save(update_fields=["weekday"])
        services.apply_series_change(self.series, now=NOW)

        for lesson, status in (
            (done, LessonStatus.DONE),
            (cancelled, LessonStatus.CANCELLED),
            (moved, LessonStatus.MOVED),
        ):
            lesson.refresh_from_db()
            self.assertEqual(lesson.status, status)
            self.assertEqual(lesson.starts_at_utc.astimezone(UTC).hour, 7)

    def test_weekday_change_moves_the_whole_series(self):
        """Вторники исчезают, появляются четверги. И вторники не воскресают."""
        self.series.weekday = Weekday.THURSDAY
        self.series.save(update_fields=["weekday"])

        result = services.apply_series_change(self.series, now=NOW)

        thursdays = [date(2026, 9, 10), date(2026, 9, 17), date(2026, 9, 24), date(2026, 10, 1)]
        self.assertEqual((result.deleted, result.created, result.updated), (4, 4, 0))
        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)), thursdays
        )

        services.extend_schedule(now=NOW)
        self.assertEqual(
            list(Lesson.objects.values_list("series_date", flat=True)), thursdays
        )

    def test_deactivated_series_clears_future_lessons(self):
        self.series.is_active = False
        self.series.save(update_fields=["is_active"])

        result = services.apply_series_change(self.series, now=NOW)

        self.assertEqual((result.deleted, result.created), (4, 0))
        self.assertEqual(Lesson.objects.count(), 0)

    def test_past_lessons_are_left_alone(self):
        """Урок уже прошёл — трогать его нельзя, даже если дата попадает в диапазон."""
        past = make_lesson(
            self.student,
            series=self.series,
            series_date=date(2026, 9, 1),
            starts_at_utc=utc(2026, 9, 1, 7),
        )
        self.series.time_local = time(18, 0)
        self.series.save(update_fields=["time_local"])

        services.apply_series_change(self.series, from_date=date(2026, 8, 1), now=NOW)

        past.refresh_from_db()
        self.assertEqual(past.starts_at_utc, utc(2026, 9, 1, 7))

    def test_closed_day_is_dropped_on_change(self):
        """День закрыли исключением — урок на нём при пересборке уходит."""
        make_exception(TUESDAYS[2], type=ExceptionType.CLOSED)

        result = services.apply_series_change(self.series, now=NOW)

        self.assertEqual(result.deleted, 1)
        self.assertFalse(Lesson.objects.filter(series_date=TUESDAYS[2]).exists())
