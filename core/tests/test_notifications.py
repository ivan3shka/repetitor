"""Очередь уведомлений: постановка, разбор, плашки в кабинете. §10 ТЗ."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core import notifications, services
from core.choices import (
    ContactType,
    LessonStatus,
    NotificationKind,
    NotificationStatus,
    RequestKind,
    RequestStatus,
    Role,
)
from core.models import Lead, Notification, RescheduleRequest
from core.tests.base import TestCase
from core.tests.factories import (
    PASSWORD,
    make_homework,
    make_lesson,
    make_student,
    make_tutor,
)

BUENOS_AIRES = "America/Argentina/Buenos_Aires"
TUTOR_CHAT = 200
STUDENT_CHAT = 100


def _tutor_local(tutor, hour, minute=0):
    """Момент по UTC, в который у репетитора на часах указанное время.

    Сводка привязана к утру репетитора, а тесты гоняются в любое время суток —
    без этого они падали бы через раз (§15 ТЗ).
    """
    local = timezone.now().astimezone(ZoneInfo(tutor.timezone)).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    return local.astimezone(ZoneInfo("UTC"))


class FakeTelegram:
    """Отправка, которая никуда не ходит. Считает вызовы и умеет ломаться."""

    def __init__(self, error=""):
        self.error = error
        self.calls = []

    def __call__(self, chat_id, text, buttons=()):
        self.calls.append((chat_id, text, list(buttons)))
        return self.error


class QueueTests(TestCase):
    """Постановка в очередь и её разбор."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(telegram_id=STUDENT_CHAT, timezone=BUENOS_AIRES)
        self.telegram = FakeTelegram()

    def test_same_key_is_queued_once(self):
        first = services.enqueue(
            self.student, NotificationKind.THREAD_REPLY, "message:1", "привет"
        )
        second = services.enqueue(
            self.student, NotificationKind.THREAD_REPLY, "message:1", "привет ещё раз"
        )

        self.assertIsNotNone(first)
        self.assertIsNone(second, "второй раз тот же ключ ничего не создаёт")
        self.assertEqual(Notification.objects.count(), 1)

    def test_empty_text_is_not_queued(self):
        self.assertIsNone(
            services.enqueue(
                self.student, NotificationKind.THREAD_REPLY, "message:2", "   "
            )
        )
        self.assertEqual(Notification.objects.count(), 0)

    def test_sent_notification_is_not_sent_again(self):
        """Главное правило очереди: повторный запуск не шлёт дубли."""
        services.enqueue(
            self.student, NotificationKind.THREAD_REPLY, "message:3", "Ответ репетитора"
        )

        first = services.deliver_pending(self.telegram)
        second = services.deliver_pending(self.telegram)

        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["sent"], 0)
        self.assertEqual(len(self.telegram.calls), 1, "второй заход шлёт пустоту")

        notification = Notification.objects.get()
        self.assertEqual(notification.status, NotificationStatus.SENT)
        self.assertIsNotNone(notification.sent_at)
        self.assertEqual(notification.attempts, 1)

    def test_text_goes_to_the_right_chat(self):
        services.enqueue(
            self.student, NotificationKind.THREAD_REPLY, "message:4", "Ответ"
        )
        services.enqueue(self.tutor, NotificationKind.NEW_LEAD, "lead:1", "Заявка")

        services.deliver_pending(self.telegram)

        self.assertEqual(
            sorted(chat for chat, _text, _buttons in self.telegram.calls),
            [STUDENT_CHAT, TUTOR_CHAT],
        )

    def test_student_without_telegram_does_not_break_the_queue(self):
        """Нет чата — не ошибка: событие останется плашкой, очередь идёт дальше."""
        offline = make_student(email="offline@test.local", full_name="Пётр Без Чата")
        services.enqueue(
            offline, NotificationKind.THREAD_REPLY, "message:5", "Ответ Петру"
        )
        services.enqueue(
            self.student, NotificationKind.THREAD_REPLY, "message:6", "Ответ Ане"
        )

        stats = services.deliver_pending(self.telegram)

        self.assertEqual(stats["cabinet"], 1)
        self.assertEqual(stats["sent"], 1)
        self.assertEqual(
            [chat for chat, _text, _buttons in self.telegram.calls],
            [STUDENT_CHAT],
            "тому, у кого нет чата, ничего не отправляли",
        )
        self.assertEqual(
            Notification.objects.get(user=offline).status, NotificationStatus.CABINET
        )

    def test_cabinet_notification_is_not_retried(self):
        offline = make_student(email="offline@test.local")
        services.enqueue(offline, NotificationKind.THREAD_REPLY, "message:7", "Ответ")

        services.deliver_pending(self.telegram)
        services.deliver_pending(self.telegram)

        notification = Notification.objects.get()
        self.assertEqual(notification.attempts, 0)
        self.assertEqual(notification.status, NotificationStatus.CABINET)

    def test_failure_keeps_the_notification_in_the_queue(self):
        broken = FakeTelegram(error="Bad Gateway")
        services.enqueue(
            self.student, NotificationKind.THREAD_REPLY, "message:8", "Ответ"
        )

        stats = services.deliver_pending(broken)

        notification = Notification.objects.get()
        self.assertEqual(stats["retry"], 1)
        self.assertEqual(notification.status, NotificationStatus.PENDING)
        self.assertEqual(notification.attempts, 1)
        self.assertIn("Bad Gateway", notification.last_error)

    def test_attempts_run_out_and_the_banner_takes_over(self):
        """Сутки не получалось — событие не пропадает, а ждёт в кабинете."""
        broken = FakeTelegram(error="Bad Gateway")
        services.enqueue(
            self.student, NotificationKind.THREAD_REPLY, "message:9", "Ответ"
        )

        for _ in range(services.MAX_ATTEMPTS + 2):
            services.deliver_pending(broken, now=timezone.now() + timedelta(hours=2))

        notification = Notification.objects.get()
        self.assertEqual(notification.status, NotificationStatus.CABINET)
        self.assertEqual(
            len(broken.calls),
            services.MAX_ATTEMPTS,
            "после отказа очередь перестаёт долбиться в телеграм",
        )
        self.assertEqual(
            [item.text for item in services.cabinet_notifications(self.student)],
            ["Ответ"],
        )

    def test_future_notification_waits(self):
        services.enqueue(
            self.student,
            NotificationKind.LESSON_SOON,
            "lesson-soon:1",
            "Урок через час",
            send_after=timezone.now() + timedelta(hours=2),
        )

        stats = services.deliver_pending(self.telegram)

        self.assertEqual(stats["sent"], 0)
        self.assertEqual(
            Notification.objects.get().status, NotificationStatus.PENDING
        )


class DeliveryWindowTests(TransactionTestCase):
    """Отправка идёт вне транзакции, и заход ограничен по времени.

    TransactionTestCase здесь обязателен: обычный TestCase заворачивает тест
    в транзакцию, и внутри неё «мы в транзакции или нет» уже не спросишь —
    ответ всегда «да».
    """

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(telegram_id=STUDENT_CHAT)

    def enqueue(self, number):
        return services.enqueue(
            self.student,
            NotificationKind.THREAD_REPLY,
            f"message:{number}",
            f"Ответ {number}",
        )

    def test_запрос_в_телеграм_идёт_вне_транзакции(self):
        """Иначе транзакция живёт столько же, сколько ответ идёт по сети."""
        seen = []

        def send(chat_id, text, buttons=()):
            seen.append(connection.in_atomic_block)
            return ""

        self.enqueue(1)
        services.deliver_pending(send)

        self.assertEqual(seen, [False], "отправка всё ещё внутри транзакции")

    def test_попытка_засчитана_до_отправки(self):
        """Падение посреди отправки не должно обнулять счётчик попыток.

        Раньше отметка о попытке лежала в той же транзакции, что и запрос:
        контейнер умирал — откатывалось всё, включая её.
        """
        def send(chat_id, text, buttons=()):
            notification = Notification.objects.get()
            self.assertEqual(
                notification.attempts, 1, "попытка не записана до отправки"
            )
            self.assertGreater(
                notification.send_after,
                timezone.now(),
                "уведомление в работе, а из очереди его всё ещё видно",
            )
            raise RuntimeError("контейнер умер посреди отправки")

        self.enqueue(2)
        stats = services.deliver_pending(send)

        notification = Notification.objects.get()
        self.assertEqual(stats["crashed"], 1)
        self.assertEqual(notification.attempts, 1)
        self.assertEqual(notification.status, NotificationStatus.PENDING)

    def test_сорвавшееся_уведомление_не_роняет_остальные(self):
        first, second = self.enqueue(3), self.enqueue(4)
        sent = []

        def send(chat_id, text, buttons=()):
            if text.endswith("3"):
                raise RuntimeError("это упало")
            sent.append(text)
            return ""

        stats = services.deliver_pending(send)

        self.assertEqual(stats["crashed"], 1)
        self.assertEqual(stats["sent"], 1)
        self.assertEqual(sent, ["Ответ 4"])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, NotificationStatus.PENDING)
        self.assertEqual(second.status, NotificationStatus.SENT)

    def test_заход_останавливается_по_времени(self):
        """Что не успели — достаётся следующему заходу, а не тянет этот."""
        for number in range(5, 8):
            self.enqueue(number)

        stats = services.deliver_pending(
            FakeTelegram(), budget=timedelta(seconds=0)
        )

        self.assertEqual(stats["sent"], 1, "должно уйти ровно одно, потом стоп")
        self.assertEqual(stats["skipped"], 2)
        self.assertEqual(
            Notification.objects.filter(
                status=NotificationStatus.PENDING
            ).count(),
            2,
            "недоделанные остаются в очереди",
        )

    def test_следующий_заход_доделывает_остаток(self):
        for number in range(8, 11):
            self.enqueue(number)
        telegram = FakeTelegram()

        services.deliver_pending(telegram, budget=timedelta(seconds=0))
        services.deliver_pending(telegram)

        self.assertEqual(
            Notification.objects.filter(status=NotificationStatus.SENT).count(), 3
        )


class ThreadReadOnDeliveryTests(TestCase):
    """Ответ дошёл до чата — плашка непрочитанного в кабинете гаснет.

    Экрана ленты у ученика в боте нет: ответ репетитора приходит ему обычным
    сообщением, целиком. Гасить счётчик после этого было некому, и плашка
    «есть непрочитанное» висела в кабинете вечно (§7 и §10 ТЗ).
    """

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(telegram_id=STUDENT_CHAT, timezone=BUENOS_AIRES)
        self.telegram = FakeTelegram()

    def test_delivered_reply_clears_the_student_counter(self):
        services.post_message(
            student=self.student, author=self.tutor, text="Смотри пример"
        )
        self.assertEqual(services.unread_for_student(self.student), 1)

        services.deliver_pending(self.telegram)

        self.assertEqual(services.unread_for_student(self.student), 0)

    def test_delivered_homework_check_clears_it_too(self):
        homework = make_homework(self.student)
        services.post_message(
            student=self.student,
            author=self.tutor,
            text="Всё верно",
            homework=homework,
        )

        services.deliver_pending(self.telegram)

        self.assertEqual(services.unread_for_student(self.student), 0)

    def test_undelivered_reply_keeps_the_banner(self):
        """Без Telegram плашка и есть само уведомление — гасить её рано."""
        offline = make_student(email="offline@test.local", full_name="Пётр Без Чата")
        services.post_message(student=offline, author=self.tutor, text="Ответ Петру")

        services.deliver_pending(self.telegram)

        self.assertEqual(services.unread_for_student(offline), 1)

    def test_the_tutor_queue_is_not_cleared_by_delivery(self):
        """«Непрочитанные» репетитора — очередь работы, снимается ответом."""
        services.post_message(
            student=self.student, author=self.student, text="Не понимаю задачу 9"
        )

        services.deliver_pending(self.telegram)

        self.assertEqual(services.get_thread(self.student).unread_for_tutor, 1)


class EventTests(TestCase):
    """События из таблицы §10 кладут записи в очередь."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(telegram_id=STUDENT_CHAT, timezone=BUENOS_AIRES)

    def test_lead_notifies_the_tutor(self):
        services.create_lead(
            name="Мария",
            contact="@maria",
            contact_type=ContactType.TELEGRAM,
            language="ru",
            consent=True,
        )

        notification = Notification.objects.get(kind=NotificationKind.NEW_LEAD)
        self.assertEqual(notification.user, self.tutor)
        self.assertIn("Мария", notification.text)
        self.assertEqual(Lead.objects.count(), 1)

    def test_student_message_notifies_the_tutor_with_the_mark(self):
        services.post_message(
            student=self.student, author=self.student, text="Не понимаю задачу 9"
        )

        notification = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE)
        self.assertEqual(notification.user, self.tutor)
        self.assertIn(f"#{self.student.pk}", notification.text)
        self.assertIn("Не понимаю задачу 9", notification.text)

    def test_tutor_reply_notifies_the_student(self):
        services.post_message(
            student=self.student, author=self.tutor, text="Смотри пример на странице 40"
        )

        notification = Notification.objects.get()
        self.assertEqual(notification.user, self.student)
        self.assertEqual(notification.kind, NotificationKind.THREAD_REPLY)
        self.assertIn("Смотри пример", notification.text)

    def test_submission_carries_the_homework_mark_to_the_tutor(self):
        """По этой пометке ответ реплаем в боте попадёт в ту же домашку."""
        homework = make_homework(self.student)
        services.post_message(
            student=self.student,
            author=self.student,
            text="Вот моя работа",
            homework=homework,
            is_submission=True,
        )

        notification = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE)
        self.assertIn(f"#дз{homework.pk}", notification.text)
        # Пометка ученика от пометки домашки не страдает: разбираются они
        # разными регулярками и находят каждая своё.
        self.assertEqual(
            notifications.student_id_in(notification.text), self.student.pk
        )
        self.assertEqual(
            notifications.homework_id_in(notification.text), homework.pk
        )

    def test_a_plain_question_has_no_homework_mark(self):
        services.post_message(
            student=self.student, author=self.student, text="А когда контрольная?"
        )

        notification = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE)
        self.assertIsNone(notifications.homework_id_in(notification.text))

    def test_reply_to_a_homework_is_a_check(self):
        homework = make_homework(self.student)
        services.post_message(
            student=self.student,
            author=self.tutor,
            text="Всё верно",
            homework=homework,
        )

        notification = Notification.objects.get()
        self.assertEqual(notification.kind, NotificationKind.HOMEWORK_CHECKED)
        self.assertEqual(
            notification.link, reverse("homework", args=[homework.pk])
        )

    def test_review_notifies_the_tutor(self):
        services.create_review(self.student, rating=5, text="Спасибо!")

        notification = Notification.objects.get(kind=NotificationKind.NEW_REVIEW)
        self.assertEqual(notification.user, self.tutor)
        self.assertIn("5 из 5", notification.text)

    def test_tutor_cancellation_notifies_the_student(self):
        lesson = make_lesson(self.student)

        services.cancel_lesson(lesson, by=Role.TUTOR, reason="Заболел")

        lesson.refresh_from_db()
        self.assertEqual(lesson.status, LessonStatus.CANCELLED)
        notification = Notification.objects.get(
            kind=NotificationKind.LESSON_CANCELLED
        )
        self.assertEqual(notification.user, self.student)
        self.assertIn("Заболел", notification.text)

    def test_student_cancellation_does_not_notify_the_student(self):
        """Свою же отмену ученику пересказывать незачем."""
        lesson = make_lesson(self.student)
        services.cancel_lesson(lesson, by=Role.STUDENT)
        self.assertFalse(
            Notification.objects.filter(
                kind=NotificationKind.LESSON_CANCELLED
            ).exists()
        )

    def test_fifth_lesson_invites_to_leave_a_review(self):
        for number in range(services.REVIEW_AFTER_LESSONS):
            lesson = make_lesson(
                self.student, starts_at_utc=timezone.now() - timedelta(days=number + 1)
            )
            services.mark_lesson_done(lesson)

        self.student.student_profile.refresh_from_db()
        self.assertEqual(
            self.student.student_profile.lessons_done_count,
            services.REVIEW_AFTER_LESSONS,
        )
        self.assertEqual(
            Notification.objects.filter(
                kind=NotificationKind.REVIEW_INVITE
            ).count(),
            1,
        )

    def test_review_is_offered_only_once(self):
        for number in range(services.REVIEW_AFTER_LESSONS + 3):
            lesson = make_lesson(
                self.student, starts_at_utc=timezone.now() - timedelta(days=number + 1)
            )
            services.mark_lesson_done(lesson)

        self.assertEqual(
            Notification.objects.filter(
                kind=NotificationKind.REVIEW_INVITE
            ).count(),
            1,
        )

    def test_marking_the_same_lesson_twice_counts_once(self):
        lesson = make_lesson(
            self.student, starts_at_utc=timezone.now() - timedelta(hours=2)
        )
        services.mark_lesson_done(lesson)
        services.mark_lesson_done(lesson)

        self.student.student_profile.refresh_from_db()
        self.assertEqual(self.student.student_profile.lessons_done_count, 1)

    def test_reschedule_events_are_ready_for_the_next_step(self):
        """Переносы появятся на шаге 8, а их уведомления умеют вставать в очередь."""
        lesson = make_lesson(self.student)
        request = RescheduleRequest.objects.create(
            lesson=lesson,
            kind=RequestKind.MOVE,
            requested_starts_at_utc=lesson.starts_at_utc + timedelta(days=1),
        )

        services.notify_tutor_about_reschedule(request)
        request.status = RequestStatus.APPROVED
        request.tutor_comment = "Хорошо"
        services.notify_student_about_reschedule(request)

        self.assertEqual(
            Notification.objects.get(
                kind=NotificationKind.RESCHEDULE_REQUEST
            ).user,
            self.tutor,
        )
        resolved = Notification.objects.get(
            kind=NotificationKind.RESCHEDULE_RESOLVED
        )
        self.assertEqual(resolved.user, self.student)
        self.assertIn("Хорошо", resolved.text)


class ReminderTests(TestCase):
    """События по времени: напоминания и сводка."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT, timezone=BUENOS_AIRES)
        self.student = make_student(telegram_id=STUDENT_CHAT, timezone=BUENOS_AIRES)
        # День у репетитора в разгаре: утренняя сводка в это время не
        # собирается и не мешает считать напоминания.
        self.now = _tutor_local(self.tutor, hour=15)

    def test_lesson_gets_a_reminder_a_day_before(self):
        make_lesson(self.student, starts_at_utc=self.now + timedelta(hours=20))

        services.enqueue_due_reminders(now=self.now)

        notification = Notification.objects.get()
        self.assertEqual(notification.kind, NotificationKind.LESSON_TOMORROW)
        self.assertEqual(notification.user, self.student)

    def test_reminders_are_not_repeated_on_every_run(self):
        make_lesson(self.student, starts_at_utc=self.now + timedelta(hours=20))

        services.enqueue_due_reminders(now=self.now)
        services.enqueue_due_reminders(now=self.now + timedelta(minutes=5))
        services.enqueue_due_reminders(now=self.now + timedelta(minutes=10))

        self.assertEqual(Notification.objects.count(), 1)

    def test_hour_before_reminder_carries_the_link(self):
        self.student.student_profile.meet_link = "https://meet.example/anna"
        self.student.student_profile.save()
        make_lesson(self.student, starts_at_utc=self.now + timedelta(minutes=40))

        services.enqueue_due_reminders(now=self.now)

        notification = Notification.objects.get()
        self.assertEqual(notification.kind, NotificationKind.LESSON_SOON)
        self.assertIn("https://meet.example/anna", notification.text)

    def test_both_reminders_reach_the_same_lesson(self):
        lesson = make_lesson(self.student, starts_at_utc=self.now + timedelta(hours=20))

        services.enqueue_due_reminders(now=self.now)
        # Через двадцать часов до урока остаётся сорок минут.
        services.enqueue_due_reminders(now=lesson.starts_at_utc - timedelta(minutes=40))

        self.assertEqual(
            sorted(
                Notification.objects.filter(
                    key__startswith="lesson-"
                ).values_list("kind", flat=True)
            ),
            sorted([NotificationKind.LESSON_SOON, NotificationKind.LESSON_TOMORROW]),
        )

    def test_cancelled_lesson_is_not_reminded_about(self):
        make_lesson(
            self.student,
            starts_at_utc=self.now + timedelta(hours=20),
            status=LessonStatus.CANCELLED,
        )

        services.enqueue_due_reminders(now=self.now)

        self.assertFalse(
            Notification.objects.filter(
                kind=NotificationKind.LESSON_TOMORROW
            ).exists()
        )

    def test_unsubmitted_homework_is_reminded_about(self):
        make_homework(self.student, due_at_utc=self.now + timedelta(hours=20))

        services.enqueue_due_reminders(now=self.now)

        self.assertTrue(
            Notification.objects.filter(
                kind=NotificationKind.HOMEWORK_DUE, user=self.student
            ).exists()
        )

    def test_submitted_homework_is_left_alone(self):
        homework = make_homework(self.student, due_at_utc=self.now + timedelta(hours=20))
        services.post_message(
            student=self.student,
            author=self.student,
            text="Готово",
            homework=homework,
            is_submission=True,
        )

        services.enqueue_due_reminders(now=self.now)

        self.assertFalse(
            Notification.objects.filter(
                kind=NotificationKind.HOMEWORK_DUE
            ).exists()
        )

    def test_digest_goes_out_in_the_morning(self):
        morning = _tutor_local(self.tutor, hour=8, minute=30)
        make_lesson(self.student, starts_at_utc=morning + timedelta(hours=4))
        make_homework(self.student, due_at_utc=morning - timedelta(days=1))

        services.enqueue_due_reminders(now=morning)

        notification = Notification.objects.get(kind=NotificationKind.DAILY_DIGEST)
        self.assertEqual(notification.user, self.tutor)
        self.assertIn("Анна Соколова", notification.text)
        self.assertIn("Не сдали домашку", notification.text)

    def test_digest_is_collected_once_a_day(self):
        morning = _tutor_local(self.tutor, hour=8, minute=30)

        services.enqueue_due_reminders(now=morning)
        services.enqueue_due_reminders(now=morning + timedelta(minutes=5))
        services.enqueue_due_reminders(now=morning + timedelta(hours=2))

        self.assertEqual(
            Notification.objects.filter(
                kind=NotificationKind.DAILY_DIGEST
            ).count(),
            1,
        )

    def test_digest_is_not_collected_at_night(self):
        services.enqueue_due_reminders(now=_tutor_local(self.tutor, hour=1))

        self.assertFalse(
            Notification.objects.filter(
                kind=NotificationKind.DAILY_DIGEST
            ).exists()
        )


class CommandTests(TestCase):
    """Команда send_notifications: её зовёт cron раз в пять минут."""

    def setUp(self):
        super().setUp()
        # Ни у кого нет Telegram: команда зовёт настоящую отправку, а в тестах
        # токена нет и ходить наружу нельзя. Всё уходит плашками в кабинет.
        self.tutor = make_tutor(timezone=BUENOS_AIRES)
        self.student = make_student(timezone=BUENOS_AIRES)

    def test_command_queues_and_delivers(self):
        make_lesson(self.student, starts_at_utc=timezone.now() + timedelta(hours=20))

        call_command("send_notifications")

        notification = Notification.objects.get(kind=NotificationKind.LESSON_TOMORROW)
        # Telegram у ученика не привязан — уведомление стало плашкой.
        self.assertEqual(notification.status, NotificationStatus.CABINET)

    def test_second_run_changes_nothing(self):
        make_lesson(self.student, starts_at_utc=timezone.now() + timedelta(hours=20))

        call_command("send_notifications")
        before = list(
            Notification.objects.values_list("key", "status", "attempts").order_by("key")
        )
        call_command("send_notifications")

        self.assertEqual(
            list(
                Notification.objects.values_list(
                    "key", "status", "attempts"
                ).order_by("key")
            ),
            before,
            "второй запуск не добавляет записей и не шлёт заново",
        )


class CabinetBannerTests(TestCase):
    """У кого нет Telegram — событие видно плашкой в кабинете (§10 ТЗ)."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(timezone=BUENOS_AIRES)
        self.client.login(email=self.student.email, password=PASSWORD)

    def _queue_reply(self):
        services.post_message(
            student=self.student, author=self.tutor, text="Смотри пример на странице 40"
        )
        services.deliver_pending(FakeTelegram())

    def test_banner_is_shown_on_the_cabinet_home(self):
        self._queue_reply()

        response = self.client.get(reverse("cabinet"))

        self.assertContains(response, "Смотри пример на странице 40")

    def test_banner_is_not_shown_twice(self):
        self._queue_reply()

        self.client.get(reverse("cabinet"))
        response = self.client.get(reverse("cabinet"))

        self.assertNotContains(response, "Смотри пример на странице 40")

    def test_pending_notification_is_not_a_banner_yet(self):
        """Очередь ещё не разобрана — плашки нет: вдруг уйдёт в Telegram."""
        services.post_message(student=self.student, author=self.tutor, text="Ответ")

        response = self.client.get(reverse("cabinet"))

        self.assertNotContains(response, "Ответ")

    def test_another_student_sees_nothing(self):
        stranger = make_student(email="stranger@test.local", full_name="Диего Лопес")
        services.enqueue(
            stranger, NotificationKind.THREAD_REPLY, "message:100", "Чужая тайна"
        )
        services.deliver_pending(FakeTelegram())

        response = self.client.get(reverse("cabinet"))

        self.assertNotContains(response, "Чужая тайна")


class TextTests(TestCase):
    """Тексты пишутся на языке и в поясе получателя."""

    def setUp(self):
        super().setUp()
        self.student = make_student(timezone=BUENOS_AIRES)

    def test_time_is_shown_in_the_student_timezone(self):
        starts_at = timezone.now().replace(
            hour=23, minute=0, second=0, microsecond=0
        ) + timedelta(days=1)
        lesson = make_lesson(self.student, starts_at_utc=starts_at)

        text = notifications.lesson_tomorrow(self.student, lesson)

        local = starts_at.astimezone(ZoneInfo(BUENOS_AIRES))
        self.assertIn(f"{local:%H:%M}", text)
        self.assertNotIn(f"{starts_at:%H:%M}", text)

    def test_mark_survives_the_round_trip(self):
        text = notifications.with_reply_mark("Аня", self.student)
        self.assertEqual(notifications.student_id_in(text), self.student.pk)
        self.assertIsNone(notifications.homework_id_in(text))
        self.assertIsNone(notifications.student_id_in("без пометки"))
