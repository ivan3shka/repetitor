"""Переносы, отмены и отмена отмены. §5 ТЗ.

Время в тестах отсчитывается от «сейчас» и всегда с запасом больше суток:
именно суточная отсечка отделяет то, что ученику ещё можно трогать, от того,
что уже нельзя. Окна доступности заводятся под тот день недели, на который
попадает нужный момент, — иначе слота просто не существует.
"""

import threading
from datetime import time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone, translation

from core import services
from core.choices import (
    Duration,
    LessonStatus,
    Mode,
    NotificationKind,
    RequestKind,
    RequestStatus,
    Role,
)
from core.models import Homework, Lesson, Notification, RescheduleRequest
from core.tests.base import TestCase
from core.tests.factories import (
    make_availability,
    make_hold,
    make_lesson,
    make_student,
    make_tutor,
)

UTC = ZoneInfo("UTC")
MOSCOW = "Europe/Moscow"  # UTC+3


def in_days(days, hour):
    """Момент через столько-то дней, ровно в указанный час по UTC."""
    return (timezone.now() + timedelta(days=days)).astimezone(UTC).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )


def window_for(moment, hour_from=9, hour_to=13):
    """Окно доступности того дня недели, на который попадает момент."""
    return make_availability(
        weekday=moment.weekday(),
        time_from=time(hour_from, 0),
        time_to=time(hour_to, 0),
    )


class RescheduleTestCase(TestCase):
    """Общая обстановка: репетитор в UTC, ученик, урок и окно под перенос."""

    def setUp(self):
        super().setUp()
        # Репетитор в UTC: в тестах про перенос пояса не главное, а числа
        # так читаются глазами.
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone="UTC")
        self.lesson = make_lesson(
            self.student, starts_at_utc=in_days(5, 10), duration_minutes=Duration.SHORT
        )
        # Куда переносим: другой день, внутри рабочего окна.
        self.slot = in_days(7, 10)
        window_for(self.slot)


class RequestMoveTests(RescheduleTestCase):
    """Запрос ученика на перенос."""

    def test_request_holds_the_slot_for_48_hours(self):
        before = timezone.now()

        request = services.request_move(self.lesson, self.slot, comment="Олимпиада")

        self.assertEqual(request.kind, RequestKind.MOVE)
        self.assertEqual(request.status, RequestStatus.PENDING)
        self.assertEqual(request.requested_starts_at_utc, self.slot)
        self.assertEqual(request.student_comment, "Олимпиада")
        self.assertGreaterEqual(
            request.hold_until, before + services.HOLD_TIME - timedelta(minutes=1)
        )

    def test_held_slot_disappears_for_everyone_else(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        day = self.slot.date()

        services.request_move(self.lesson, self.slot)

        starts = [
            slot.starts_at for slot in services.get_free_slots(other, day, day)
        ]
        self.assertNotIn(self.slot, starts)

    def test_the_tutor_is_told(self):
        services.request_move(self.lesson, self.slot)

        notification = Notification.objects.get(
            kind=NotificationKind.RESCHEDULE_REQUEST
        )
        self.assertEqual(notification.user, self.tutor)
        self.assertIn("просит перенести", notification.text)

    def test_the_lesson_itself_does_not_block_the_new_slot(self):
        """Урок сдвигают на полчаса: сам с собой он не пересекается."""
        near = self.lesson.starts_at_utc + timedelta(minutes=30)
        window_for(self.lesson.starts_at_utc)

        request = services.request_move(self.lesson, near)

        self.assertEqual(request.requested_starts_at_utc, near)

    def test_less_than_a_day_before_the_lesson_is_refused(self):
        soon = make_lesson(self.student, starts_at_utc=timezone.now() + timedelta(hours=5))

        with self.assertRaises(services.RescheduleError):
            services.request_move(soon, self.slot)

    def test_a_slot_closer_than_24_hours_is_refused(self):
        near = timezone.now() + timedelta(hours=5)
        window_for(near)

        with self.assertRaises(services.RescheduleError):
            services.request_move(self.lesson, near)

    def test_second_request_for_the_same_lesson_is_refused(self):
        services.request_move(self.lesson, self.slot)

        with self.assertRaises(services.RescheduleError):
            services.request_move(self.lesson, self.slot + timedelta(hours=1))

    def test_busy_slot_is_refused(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.slot)

        with self.assertRaises(services.SlotTaken):
            services.request_move(self.lesson, self.slot)

    def test_slot_outside_the_working_hours_is_refused(self):
        with self.assertRaises(services.SlotTaken):
            services.request_move(self.lesson, self.slot.replace(hour=23))

    def test_cancelled_lesson_cannot_be_moved(self):
        services.cancel_lesson(self.lesson, by=Role.TUTOR)

        with self.assertRaises(services.RescheduleError):
            services.request_move(self.lesson, self.slot)


class ResolveTests(RescheduleTestCase):
    """Решение репетитора: подтверждение и отказ."""

    def setUp(self):
        super().setUp()
        self.request = services.request_move(self.lesson, self.slot, comment="Прошу")

    def test_approval_moves_the_lesson(self):
        services.resolve_reschedule(self.request, approved=True)

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.MOVED)
        new_lesson = Lesson.objects.get(status=LessonStatus.PLANNED)
        self.assertEqual(new_lesson.starts_at_utc, self.slot)
        self.assertEqual(new_lesson.duration_minutes, self.lesson.duration_minutes)
        self.assertEqual(new_lesson.mode, self.lesson.mode)
        self.assertEqual(new_lesson.student, self.student)

    def test_homework_travels_with_the_lesson(self):
        homework = Homework.objects.create(
            lesson=self.lesson, text="Номера 5–9", due_at_utc=in_days(6, 12)
        )

        services.resolve_reschedule(self.request, approved=True)

        homework.refresh_from_db()
        self.assertEqual(homework.lesson.starts_at_utc, self.slot)

    def test_approval_releases_the_hold_and_tells_the_student(self):
        services.resolve_reschedule(self.request, approved=True, tutor_comment="Ок")

        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.APPROVED)
        self.assertIsNone(self.request.hold_until)
        self.assertIsNotNone(self.request.resolved_at)
        notification = Notification.objects.get(
            kind=NotificationKind.RESCHEDULE_RESOLVED
        )
        self.assertEqual(notification.user, self.student)
        self.assertIn("Ок", notification.text)

    def test_approval_of_a_past_slot_is_refused(self):
        """Запрос мог пролежать неделю: подтверждать его в прошлое нельзя.

        Раньше такое подтверждение спокойно создавало урок задним числом.
        """
        later = self.slot + timedelta(hours=1)

        with self.assertRaises(services.RescheduleError):
            services.resolve_reschedule(self.request, approved=True, now=later)

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)
        self.assertEqual(Lesson.objects.count(), 1, "урок задним числом не создан")

    def test_rejection_of_a_past_slot_still_works(self):
        """Отклонить залежавшийся запрос надо уметь — иначе очередь не разобрать."""
        later = self.slot + timedelta(hours=1)

        services.resolve_reschedule(
            self.request, approved=False, tutor_comment="Поздно", now=later
        )

        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.REJECTED)

    def test_approval_is_refused_when_the_lesson_is_already_gone(self):
        """Урок отменили, пока запрос лежал: переносить больше нечего."""
        services.cancel_lesson(self.lesson, by=Role.TUTOR, reason="Заболел")

        with self.assertRaises(services.RescheduleError):
            services.resolve_reschedule(self.request, approved=True)

        self.assertEqual(
            Lesson.objects.filter(status=LessonStatus.PLANNED).count(),
            0,
            "на месте отменённого урока появился новый",
        )

    def test_rejection_changes_nothing_but_reaches_the_student(self):
        services.resolve_reschedule(
            self.request, approved=False, tutor_comment="В это время не могу"
        )

        self.lesson.refresh_from_db()
        self.request.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)
        self.assertEqual(self.request.status, RequestStatus.REJECTED)
        self.assertEqual(Lesson.objects.count(), 1)
        notification = Notification.objects.get(
            kind=NotificationKind.RESCHEDULE_RESOLVED
        )
        self.assertIn("В это время не могу", notification.text)

    def test_a_resolved_request_is_not_resolved_twice(self):
        services.resolve_reschedule(self.request, approved=True)

        with self.assertRaises(services.RescheduleError):
            services.resolve_reschedule(self.request, approved=True)

    def test_moved_lesson_is_not_regenerated_by_the_night_job(self):
        """Дата по серии остаётся за старым уроком — второй раз он не создастся."""
        self.lesson.series_date = self.lesson.starts_at_utc.date()
        self.lesson.save(update_fields=["series_date"])

        services.resolve_reschedule(self.request, approved=True)

        self.lesson.refresh_from_db()
        new_lesson = Lesson.objects.get(status=LessonStatus.PLANNED)
        self.assertEqual(self.lesson.series_date, self.lesson.starts_at_utc.date())
        self.assertIsNone(new_lesson.series_date)

    def test_slot_taken_meanwhile_blocks_the_approval(self):
        """Пока запрос ждал, время занял другой урок. Подтверждать нечего."""
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.slot)

        with self.assertRaises(services.SlotTaken):
            services.resolve_reschedule(self.request, approved=True)

        self.request.refresh_from_db()
        self.assertEqual(
            self.request.status,
            RequestStatus.PENDING,
            "отказ не решает запрос: репетитор ещё может отклонить его с объяснением",
        )

    def test_a_taken_slot_can_still_be_rejected(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.slot)

        services.resolve_reschedule(
            self.request, approved=False, tutor_comment="Время заняли"
        )

        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.REJECTED)


class SequentialRaceTests(RescheduleTestCase):
    """Два запроса на одно время, решаемые подряд. Второму места уже нет."""

    def test_second_approval_is_refused(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        other_lesson = make_lesson(other, starts_at_utc=in_days(5, 12))
        # Удержание первого запроса истекло — поэтому второй ученик и увидел
        # этот слот свободным (§5 ТЗ: слот держится 48 часов, не дольше).
        first = make_hold(
            self.lesson, self.slot, hold_until=timezone.now() - timedelta(minutes=1)
        )
        second = services.request_move(other_lesson, self.slot)

        services.resolve_reschedule(first, approved=True)

        with self.assertRaises(services.SlotTaken):
            services.resolve_reschedule(second, approved=True)
        self.assertEqual(
            Lesson.objects.filter(
                starts_at_utc=self.slot, status=LessonStatus.PLANNED
            ).count(),
            1,
            "на слот встал ровно один урок",
        )


class CancelByStudentTests(RescheduleTestCase):
    """Отмена ученика: применяется сразу, репетитора уведомляем."""

    def test_cancel_applies_at_once(self):
        services.cancel_by_student(self.lesson, comment="Заболел")

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.CANCELLED)
        self.assertEqual(self.lesson.cancelled_by, Role.STUDENT)
        self.assertEqual(self.lesson.cancel_reason, "Заболел")

    def test_cancel_is_recorded_and_the_tutor_is_told(self):
        request = services.cancel_by_student(self.lesson)

        self.assertEqual(request.kind, RequestKind.CANCEL)
        self.assertEqual(
            request.status,
            RequestStatus.APPROVED,
            "отмена решения не ждёт, поэтому запрос сразу решён",
        )
        self.assertIsNone(request.requested_starts_at_utc)
        notification = Notification.objects.get(
            kind=NotificationKind.RESCHEDULE_REQUEST
        )
        self.assertEqual(notification.user, self.tutor)
        self.assertIn("отменил", notification.text)

    def test_the_slot_becomes_free_again(self):
        window_for(self.lesson.starts_at_utc)
        day = self.lesson.starts_at_utc.date()
        other = make_student(email="boris@test.local", timezone="UTC")
        taken = [s.starts_at for s in services.get_free_slots(other, day, day)]
        self.assertNotIn(self.lesson.starts_at_utc, taken)

        services.cancel_by_student(self.lesson)

        freed = [s.starts_at for s in services.get_free_slots(other, day, day)]
        self.assertIn(self.lesson.starts_at_utc, freed)

    def test_less_than_a_day_before_is_refused(self):
        soon = make_lesson(self.student, starts_at_utc=timezone.now() + timedelta(hours=3))

        with self.assertRaises(services.RescheduleError):
            services.cancel_by_student(soon)


class UndoCancelTests(RescheduleTestCase):
    """Отмена отмены: пока до урока больше суток и время свободно."""

    def test_own_cancellation_comes_back(self):
        services.cancel_by_student(self.lesson)

        services.undo_cancel(self.lesson)

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)
        self.assertEqual(self.lesson.cancelled_by, "")
        self.assertEqual(self.lesson.cancel_reason, "")

    def test_a_taken_slot_cannot_be_taken_back(self):
        services.cancel_by_student(self.lesson)
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.lesson.starts_at_utc)

        self.assertFalse(services.can_undo_cancel(self.lesson))
        with self.assertRaises(services.SlotTaken):
            services.undo_cancel(self.lesson)

    def test_a_held_slot_cannot_be_taken_back_either(self):
        services.cancel_by_student(self.lesson)
        other = make_student(email="boris@test.local", timezone="UTC")
        other_lesson = make_lesson(other, starts_at_utc=in_days(6, 10))
        make_hold(other_lesson, self.lesson.starts_at_utc)

        self.assertFalse(services.can_undo_cancel(self.lesson))

    def test_the_tutors_cancellation_is_not_undone_by_the_student(self):
        services.cancel_lesson(self.lesson, by=Role.TUTOR, reason="Уезжаю")

        self.assertFalse(services.can_undo_cancel(self.lesson))
        with self.assertRaises(services.SlotTaken):
            services.undo_cancel(self.lesson)

    def test_a_day_before_the_lesson_it_is_too_late(self):
        soon = make_lesson(self.student, starts_at_utc=timezone.now() + timedelta(hours=3))
        soon.status = LessonStatus.CANCELLED
        soon.cancelled_by = Role.STUDENT
        soon.save()

        self.assertFalse(services.can_undo_cancel(soon))


class MassCancelTests(TestCase):
    """Отмена дня и недели репетитором. §5 и §8 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.first = make_student(email="anna@test.local", timezone="UTC")
        self.second = make_student(email="boris@test.local", timezone=MOSCOW)

    def test_day_cancels_every_planned_lesson_of_that_day(self):
        day = in_days(3, 10)
        morning = make_lesson(self.first, starts_at_utc=day)
        evening = make_lesson(self.second, starts_at_utc=day.replace(hour=18))
        another_day = make_lesson(self.first, starts_at_utc=in_days(4, 10))

        cancelled = services.cancel_day(day.date(), reason="Уезжаю")

        self.assertEqual(cancelled, 2)
        for lesson in (morning, evening):
            lesson.refresh_from_db()
            self.assertEqual(lesson.status, LessonStatus.CANCELLED)
            self.assertEqual(lesson.cancelled_by, Role.TUTOR)
        another_day.refresh_from_db()
        self.assertEqual(another_day.status, LessonStatus.PLANNED)

    def test_everyone_affected_gets_a_notification(self):
        day = in_days(3, 10)
        make_lesson(self.first, starts_at_utc=day)
        make_lesson(self.second, starts_at_utc=day.replace(hour=18))

        services.cancel_day(day.date(), reason="Заболел")

        notifications = Notification.objects.filter(
            kind=NotificationKind.LESSON_CANCELLED
        )
        self.assertEqual(notifications.count(), 2)
        self.assertTrue(all("Заболел" in item.text for item in notifications))

    def test_week_covers_monday_to_sunday(self):
        day = in_days(10, 10)
        monday = day - timedelta(days=day.weekday())
        first = make_lesson(self.first, starts_at_utc=monday)
        last = make_lesson(self.second, starts_at_utc=monday + timedelta(days=6))
        next_week = make_lesson(self.first, starts_at_utc=monday + timedelta(days=7))

        cancelled = services.cancel_week(day.date())

        self.assertEqual(cancelled, 2)
        for lesson in (first, last):
            lesson.refresh_from_db()
            self.assertEqual(lesson.status, LessonStatus.CANCELLED)
        next_week.refresh_from_db()
        self.assertEqual(next_week.status, LessonStatus.PLANNED)

    def test_done_lessons_are_left_alone(self):
        day = in_days(-1, 10)
        done = make_lesson(self.first, starts_at_utc=day, status=LessonStatus.DONE)

        self.assertEqual(services.cancel_day(day.date()), 0)
        done.refresh_from_db()
        self.assertEqual(done.status, LessonStatus.DONE)


class RequestQueueTests(RescheduleTestCase):
    """Очередь запросов и кнопки решения, которые видит репетитор."""

    def setUp(self):
        super().setUp()
        # Кнопки уходят в телеграм, а туда попадают только те, у кого он
        # привязан: без chat_id уведомление осталось бы плашкой в кабинете.
        self.tutor.telegram_id = 200
        self.tutor.save(update_fields=["telegram_id"])
        self.sent = []

    def send(self, chat_id, text, buttons=()):
        self.sent.append((chat_id, text, list(buttons)))
        return ""

    def buttons_of_the_last_message(self):
        services.deliver_pending(self.send)
        return [data for _chat, _text, buttons in self.sent for _label, data in buttons]

    def test_only_pending_requests_are_waiting(self):
        pending = services.request_move(self.lesson, self.slot)
        other = make_student(email="boris@test.local", timezone="UTC")
        other_lesson = make_lesson(other, starts_at_utc=in_days(5, 12))
        resolved = make_hold(other_lesson, in_days(8, 11))
        services.resolve_reschedule(resolved, approved=False)

        self.assertEqual(list(services.pending_requests()), [pending])

    def test_notification_carries_the_decision_buttons(self):
        request = services.request_move(self.lesson, self.slot)

        self.assertEqual(
            self.buttons_of_the_last_message(),
            [f"resched:ok:{request.pk}", f"resched:no:{request.pk}"],
        )

    def test_a_resolved_request_loses_its_buttons(self):
        """Пока уведомление лежало в очереди, запрос решили другим путём."""
        request = services.request_move(self.lesson, self.slot)
        services.resolve_reschedule(request, approved=False)

        self.assertNotIn(
            f"resched:ok:{request.pk}", self.buttons_of_the_last_message()
        )

    def test_a_cancellation_notification_has_no_buttons(self):
        services.cancel_by_student(self.lesson)

        self.assertEqual(self.buttons_of_the_last_message(), [])


class ForeignAccessTests(RescheduleTestCase):
    """Чужой урок не находится по номеру: §13 ТЗ."""

    def test_someone_elses_lesson_is_not_found(self):
        other = make_student(email="boris@test.local", timezone="UTC")

        self.assertIsNone(services.get_lesson(other, self.lesson.pk))
        self.assertEqual(services.get_lesson(self.student, self.lesson.pk), self.lesson)

    def test_free_slots_never_mention_other_lessons(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.slot)
        day = self.slot.date()

        slots = services.get_free_slots(self.student, day, day)

        self.assertNotIn(self.slot, [slot.starts_at for slot in slots])


class HoldExpiryTests(RescheduleTestCase):
    """Удержание слота живёт 48 часов и не дольше."""

    def test_expired_hold_frees_the_slot(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        other_lesson = make_lesson(other, starts_at_utc=in_days(5, 12))
        make_hold(
            other_lesson, self.slot, hold_until=timezone.now() - timedelta(minutes=1)
        )

        request = services.request_move(self.lesson, self.slot)

        self.assertEqual(request.requested_starts_at_utc, self.slot)

    def test_live_hold_of_another_student_blocks_the_slot(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        other_lesson = make_lesson(other, starts_at_utc=in_days(5, 12))
        make_hold(other_lesson, self.slot)

        with self.assertRaises(services.SlotTaken):
            services.request_move(self.lesson, self.slot)

    def test_expired_hold_stops_blocking_its_own_student(self):
        """Пропущенный репетитором запрос не должен запирать ученика.

        Слот через 48 часов возвращается всем остальным — значит, и автору
        запроса тоже. Иначе он не может ни перенести урок ещё раз, ни
        отменить его через перенос, и так до самого начала занятия.
        """
        stale = services.request_move(self.lesson, self.slot)
        stale.hold_until = timezone.now() - timedelta(minutes=1)
        stale.save(update_fields=["hold_until"])

        self.assertIsNone(
            services.pending_request(self.lesson),
            "истёкшее удержание всё ещё считается живым запросом",
        )

        another_slot = in_days(9, 10)
        window_for(another_slot)
        fresh = services.request_move(self.lesson, another_slot)

        self.assertEqual(fresh.requested_starts_at_utc, another_slot)
        self.assertEqual(
            RescheduleRequest.objects.filter(lesson=self.lesson).count(), 2
        )

    def test_live_hold_still_blocks_its_own_student(self):
        """Пока удержание живо, второй запрос по тому же уроку не заводится."""
        services.request_move(self.lesson, self.slot)

        another_slot = in_days(9, 10)
        window_for(another_slot)
        with self.assertRaises(services.RescheduleError):
            services.request_move(self.lesson, another_slot)

    def test_tutor_still_sees_the_expired_request_in_the_queue(self):
        """Ученика отпустили, но из очереди репетитора запрос не пропал."""
        stale = services.request_move(self.lesson, self.slot)
        stale.hold_until = timezone.now() - timedelta(minutes=1)
        stale.save(update_fields=["hold_until"])

        self.assertIn(stale, list(services.pending_requests()))


class RescheduleRequestModelTests(RescheduleTestCase):
    """Мелочи модели, на которые опирается остальное."""

    def test_request_string_mentions_the_lesson(self):
        request = services.request_move(self.lesson, self.slot)
        self.assertIn(f"{self.lesson.starts_at_utc:%d.%m.%Y}", str(request))

    def test_pending_request_is_found_by_its_lesson(self):
        request = services.request_move(self.lesson, self.slot)
        self.assertEqual(services.pending_request(self.lesson), request)

        services.resolve_reschedule(request, approved=False)
        self.assertIsNone(services.pending_request(self.lesson))

    def test_mode_and_duration_of_the_lesson_shape_the_slots(self):
        long_lesson = make_lesson(
            self.student,
            starts_at_utc=in_days(5, 15),
            duration_minutes=Duration.LONG,
            mode=Mode.OFFLINE,
        )
        window_for(long_lesson.starts_at_utc)

        slots = services.reschedule_options(long_lesson)

        self.assertTrue(slots)
        self.assertTrue(all(slot.duration_minutes == Duration.LONG for slot in slots))
        self.assertTrue(all(slot.mode == Mode.OFFLINE for slot in slots))


class RescheduleRequestCountTests(RescheduleTestCase):
    """Лимита на количество переносов нет (§5 ТЗ)."""

    def test_a_lesson_can_be_moved_again_and_again(self):
        lesson = self.lesson
        for step in range(3):
            slot = in_days(7 + step, 11)
            window_for(slot)
            request = services.request_move(lesson, slot)
            services.resolve_reschedule(request, approved=True)
            lesson = Lesson.objects.get(starts_at_utc=slot)

        self.assertEqual(RescheduleRequest.objects.count(), 3)
        self.assertEqual(
            Lesson.objects.filter(status=LessonStatus.MOVED).count(), 3
        )
        self.assertEqual(
            Lesson.objects.filter(status=LessonStatus.PLANNED).count(), 1
        )


class ConcurrentRaceTests(TransactionTestCase):
    """Гонка за слот: два подтверждения в один момент. §15 ТЗ.

    Обычный TestCase здесь не годится: он держит весь тест в одной транзакции,
    а проверить надо ровно то, что происходит между двумя настоящими. Поэтому
    TransactionTestCase, два потока и общий старт по барьеру.

    Ситуация не выдуманная: удержание слота живёт 48 часов, и, когда оно
    истекает, тот же слот успевает выбрать второй ученик. В очереди у
    репетитора оказываются два запроса на одно время.
    """

    def setUp(self):
        super().setUp()
        translation.activate(settings.LANGUAGE_CODE)
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)

        self.tutor = make_tutor(timezone="UTC")
        self.slot = in_days(7, 10)
        window_for(self.slot)

        anna = make_student(email="anna@test.local", timezone="UTC")
        boris = make_student(email="boris@test.local", timezone="UTC")
        # Первый запрос: его удержание уже истекло, поэтому слот снова
        # показался свободным — и второй ученик его выбрал.
        self.first = make_hold(
            make_lesson(anna, starts_at_utc=in_days(5, 10)),
            self.slot,
            hold_until=timezone.now() - timedelta(minutes=1),
        )
        self.second = services.request_move(
            make_lesson(boris, starts_at_utc=in_days(5, 12)), self.slot
        )

    def test_the_second_confirmation_is_refused(self):
        results = {}
        start = threading.Barrier(2)

        def approve(name, request):
            start.wait()
            try:
                services.resolve_reschedule(request, approved=True)
                results[name] = "подтверждено"
            except services.SlotTaken:
                results[name] = "отказ"
            except Exception as error:  # чтобы падение было видно, а не молчало
                results[name] = repr(error)
            finally:
                connection.close()

        threads = [
            threading.Thread(target=approve, args=("первый", self.first)),
            threading.Thread(target=approve, args=("второй", self.second)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.assertEqual(
            sorted(results.values()),
            ["отказ", "подтверждено"],
            f"ровно одно подтверждение должно пройти, получилось: {results}",
        )
        self.assertEqual(
            Lesson.objects.filter(
                starts_at_utc=self.slot, status=LessonStatus.PLANNED
            ).count(),
            1,
            "на слот встал ровно один урок",
        )
        self.assertEqual(
            RescheduleRequest.objects.filter(status=RequestStatus.PENDING).count(),
            1,
            "проигравший запрос остаётся ждать: репетитор ещё может его отклонить",
        )
