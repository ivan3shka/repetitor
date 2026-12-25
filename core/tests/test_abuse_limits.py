"""Чтобы один человек не испортил жизнь остальным. §13 ТЗ.

Каждая группа — случай, который удалось воспроизвести на копии сайта: картинка,
съедающая память, чужой Telegram, поток отмен, запертый вход, уроки друг на
друге и файлы без счёта.
"""

import threading
from datetime import date, datetime, time, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from bot.flood import LIMIT, FloodMiddleware
from core import devices, services
from core.choices import ActionKind, Duration, Mode, NotificationKind, Weekday
from core.models import (
    ActionAttempt,
    Attachment,
    Lesson,
    LessonSeries,
    Message,
    Notification,
    TelegramLinkCode,
)
from core.tests.base import MediaTestCase, TestCase
from core.tests.factories import (
    PASSWORD,
    make_lesson,
    make_series,
    make_student,
    make_tutor,
    make_upload,
)

UTC = ZoneInfo("UTC")
NOW = datetime(2026, 9, 7, 12, 0, tzinfo=UTC)  # понедельник


# --- 1. Картинки ---------------------------------------------------------------


class PictureQueueTests(TransactionTestCase):
    def test_pictures_wait_for_each_other(self):
        """Пока одна картинка обрабатывается, вторая стоит, хоть и в другом потоке."""
        done = threading.Event()

        def second():
            try:
                services._prepare_in_turn(make_upload())
                done.set()
            finally:
                connection.close()

        thread = threading.Thread(target=second)
        with services._one_picture_at_a_time():
            thread.start()
            self.assertFalse(done.wait(0.7))
        self.assertTrue(done.wait(10))
        thread.join()

    def test_broken_picture_lets_the_next_one_in(self):
        with self.assertRaises(ValidationError):
            services._prepare_in_turn(make_upload("файл.pdf"))
        services._prepare_in_turn(make_upload())


# --- 2. Telegram ---------------------------------------------------------------


class TelegramLinkSafetyTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student(telegram_id=100)
        self.client.force_login(self.student)
        self.url = reverse("telegram_connect")

    def test_no_code_without_the_password(self):
        for fields in ({}, {"password": "мимо"}):
            response = self.client.post(self.url, fields, follow=True)
            self.assertContains(response, "Пароль не подошёл")
        self.assertFalse(TelegramLinkCode.objects.exists())

    def test_password_cannot_be_guessed_here(self):
        for _ in range(5):
            self.client.post(self.url, {"password": "мимо"})
        response = self.client.post(self.url, {"password": PASSWORD}, follow=True)
        self.assertContains(response, "Слишком много неверных паролей")
        self.assertFalse(TelegramLinkCode.objects.exists())

    def test_owner_sees_that_a_chat_was_linked(self):
        code = services.issue_telegram_code(self.student).code
        services.link_telegram(code, 777, "stranger")
        self.assertContains(self.client.get(reverse("cabinet")), "@stranger")

    def test_new_password_unlinks_the_chat(self):
        code = services.issue_telegram_code(self.student).code
        services.issue_password(self.student)

        self.student.refresh_from_db()
        self.assertIsNone(self.student.telegram_id)
        with self.assertRaises(services.TelegramLinkError):
            services.link_telegram(code, 777, "")


# --- 3. Отмены -----------------------------------------------------------------


class LessonChangeLimitTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone="UTC")
        self.lesson = make_lesson(
            self.student, starts_at_utc=timezone.now() + timedelta(days=5)
        )

    def test_cancel_and_undo_stop_at_the_limit(self):
        limit, _window = services.ACTION_LIMITS[ActionKind.LESSON_CHANGE]
        for _ in range(limit):
            services.cancel_by_student(self.lesson)
            services.undo_cancel(self.lesson)
        with self.assertRaises(ValidationError):
            services.cancel_by_student(self.lesson)

        requests = Notification.objects.filter(kind=NotificationKind.RESCHEDULE_REQUEST)
        self.assertEqual(requests.count(), limit)
        # Соседу лимит чужих отмен не мешает.
        services.cancel_by_student(make_lesson(make_student(email="petr@test.local")))

    def test_reminder_overtakes_the_queue(self):
        self.student.telegram_id = 100
        self.student.save()
        for number in range(5):
            services.enqueue(
                self.student,
                NotificationKind.THREAD_REPLY,
                f"message:{number}",
                "Ответ",
                send_after=timezone.now() - timedelta(minutes=10),
            )
        services.enqueue(
            self.student,
            NotificationKind.LESSON_SOON,
            f"lesson_soon:{self.lesson.pk}",
            "Урок через час",
        )
        sent = []
        services.deliver_pending(
            lambda *args, **kwargs: sent.append(str(args) + str(kwargs)) or True,
            limit=1,
        )
        self.assertIn("Урок через час", sent[0])


# --- 4. Вход -------------------------------------------------------------------


class KnownDeviceTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(email="tutor@test.local")

    def login(self, client, password=PASSWORD, email="tutor@test.local", ip="198.51.100.1"):
        return client.post(
            reverse("login"),
            {"username": email, "password": password},
            REMOTE_ADDR=ip,
        )

    def lock_from_outside(self):
        for number in range(services.LOGIN_EMAIL_ATTEMPT_LIMIT):
            self.login(Client(), "мимо", ip=f"203.0.113.{number}")

    def known_client(self):
        client = Client()
        self.assertEqual(self.login(client).status_code, 302)
        client.post(reverse("logout"))
        return client

    def test_strangers_do_not_lock_the_owner_out(self):
        owner = self.known_client()
        self.lock_from_outside()

        self.assertEqual(self.login(Client()).status_code, 200, "чужих не пускаем")
        self.assertEqual(self.login(owner).status_code, 302)

    def test_admin_door_knows_the_device_too(self):
        self.tutor.is_staff = self.tutor.is_superuser = True
        self.tutor.save()
        owner = self.known_client()
        self.lock_from_outside()
        response = owner.post(
            reverse("admin:login"), {"username": "tutor@test.local", "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 302)

    def test_known_device_has_its_own_limit(self):
        owner = self.known_client()
        for _ in range(services.LOGIN_ATTEMPT_LIMIT):
            self.login(owner, "мимо")
        response = self.login(owner)
        self.assertContains(response, "Слишком много неудачных попыток")

    def test_cookie_opens_only_its_own_login(self):
        """Ученик входил со своего телефона — к репетитору это его не приближает."""
        make_student(email="anna@test.local")
        pupil = Client()
        self.login(pupil, email="anna@test.local")
        pupil.post(reverse("logout"))
        self.lock_from_outside()
        self.assertEqual(self.login(pupil).status_code, 200)

    def test_forged_cookie_means_nothing(self):
        self.lock_from_outside()
        stranger = Client()
        stranger.cookies[devices.COOKIE] = '{"id": "x", "users": [%d]}' % self.tutor.pk
        self.assertEqual(self.login(stranger).status_code, 200)

    def test_cookie_is_hidden_from_scripts(self):
        client = Client()
        self.login(client)
        client.get(reverse("cabinet"))
        cookie = client.cookies[devices.COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")


# --- 5. Уроки друг на друге ----------------------------------------------------


class OverlapTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.anna = make_student(email="anna@test.local", timezone="UTC")
        self.petr = make_student(
            email="petr@test.local", full_name="Пётр Иванов", timezone="UTC"
        )

    def series(self, student, hour=10, minute=0, now=NOW, **kwargs):
        return services.create_series(
            student,
            weekday=Weekday.TUESDAY,
            time_tutor=time(hour, minute),
            duration_minutes=Duration.SHORT,
            mode=Mode.ONLINE,
            active_from=now.date(),
            now=now,
            **kwargs,
        )

    def test_series_over_another_lesson_is_refused(self):
        self.series(self.anna)
        with self.assertRaises(services.SeriesOverlap) as caught:
            self.series(self.petr, 10, 30)
        self.assertIn(self.anna.full_name, caught.exception.messages[0])
        self.assertFalse(LessonSeries.objects.filter(student=self.petr).exists())
        self.assertFalse(Lesson.objects.filter(student=self.petr).exists())

    def test_back_to_back_is_not_an_overlap(self):
        self.series(self.anna)
        self.series(self.petr, 11)
        self.assertEqual(services.overlapping_lessons(NOW), [])

    def test_tutor_can_insist(self):
        self.series(self.anna)
        _series, change = self.series(self.petr, allow_overlap=True)
        self.assertTrue(change.created)
        self.assertTrue(services.overlapping_lessons(NOW))

    def test_refused_edit_leaves_the_series_alone(self):
        self.series(self.anna)
        series, _change = self.series(self.petr, 15)
        with self.assertRaises(services.SeriesOverlap):
            services.update_series(
                series,
                weekday=Weekday.TUESDAY,
                time_tutor=time(10, 0),
                duration_minutes=Duration.SHORT,
                mode=Mode.ONLINE,
                from_date=date(2026, 9, 7),
                now=NOW,
            )
        series.refresh_from_db()
        self.assertEqual(series.time_local, time(15, 0))

    def test_form_asks_before_saving(self):
        self.client.force_login(self.tutor)
        now = timezone.now()
        self.series(self.anna, now=now)
        fields = {
            "student": self.petr.pk,
            "weekday": Weekday.TUESDAY,
            "time_local": "10:00",
            "duration_minutes": Duration.SHORT,
            "mode": Mode.ONLINE,
            "start": now.date().isoformat(),
        }
        url = reverse("tutor_series_new")

        response = self.client.post(url, fields)
        self.assertContains(response, "На это время уже есть уроки")
        self.assertContains(response, 'name="allow_overlap"')
        self.assertFalse(LessonSeries.objects.filter(student=self.petr).exists())

        self.client.post(url, {**fields, "allow_overlap": "on"})
        self.assertTrue(LessonSeries.objects.filter(student=self.petr).exists())
        home = self.client.get(reverse("tutor_home"))
        self.assertContains(home, "Уроки накладываются")

    def test_night_task_reports_once(self):
        for student in (self.anna, self.petr):
            make_series(
                student,
                weekday=Weekday.TUESDAY,
                time_local=time(10, 0),
                active_from=NOW.date(),
            )
        services.extend_schedule(now=NOW)
        services.extend_schedule(now=NOW)

        alert = Notification.objects.get(kind=NotificationKind.SCHEDULE_OVERLAP)
        self.assertEqual(alert.user, self.tutor)
        self.assertIn(self.petr.full_name, alert.text)


# --- 6. Файлы, тексты, бот -----------------------------------------------------


class UploadLimitTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()

    def post(self, files=(), text="", author=None):
        return services.post_message(self.student, author or self.student, text, files)

    def test_broken_files_count_too(self):
        """Отказ откатывает сообщение, но не счётчик: сервер уже поработал."""
        with self.assertRaises(ValidationError):
            self.post([make_upload("не картинка.pdf")])
        self.assertEqual(
            ActionAttempt.objects.filter(kind=ActionKind.UPLOAD).count(), 1
        )
        self.assertFalse(Message.objects.exists())

    def test_too_many_files(self):
        limit, _window = services.ACTION_LIMITS[ActionKind.UPLOAD]
        services.reserve_uploads(self.student, [1] * limit)
        with self.assertRaises(ValidationError):
            self.post([make_upload()])
        self.post([make_upload()], author=self.tutor)  # репетитора не держим

    def test_daily_volume(self):
        self.post([make_upload()])
        Attachment.objects.update(size=services.DAILY_UPLOAD_BYTES)
        with self.assertRaises(ValidationError) as caught:
            self.post([make_upload()])
        self.assertEqual(caught.exception.code, "too_much")

    def test_full_disk_stops_files_but_not_words(self):
        with mock.patch.object(services, "free_disk_space", return_value=1024):
            with (
                self.assertLogs("core.services", "ERROR"),
                self.assertRaises(ValidationError),
            ):
                self.post([make_upload()])
            self.post(text="Без файла")
            self.assertEqual(self.client.get("/health/").status_code, 503)

    def test_endless_text_is_refused(self):
        with self.assertRaises(ValidationError):
            self.post(text="а" * (services.MAX_MESSAGE_LENGTH + 1))
        self.client.force_login(self.student)
        self.client.post(
            reverse("feedback"), {"text": "а" * (services.MAX_MESSAGE_LENGTH + 1)}
        )
        self.assertFalse(Message.objects.exists())

    def test_bot_draft_does_not_grow_forever(self):
        half = "а" * (services.MAX_MESSAGE_LENGTH // 2)
        services.add_to_draft(self.student, text=half)
        state = services.add_to_draft(self.student, text=half)
        self.assertEqual(state.texts, 1)
        self.assertTrue(state.refused)
        self.assertEqual(services.send_draft(self.student).text, half)


class FloodTests(TestCase):
    def test_one_chat_is_cut_and_others_are_not(self):
        flood = FloodMiddleware()
        with self.assertLogs("bot.flood", "WARNING"):
            answers = [flood._allow(1, now=0) for _ in range(LIMIT + 5)]
        self.assertEqual(answers.count(True), LIMIT)
        self.assertTrue(flood._allow(2, now=0))
        self.assertTrue(flood._allow(1, now=61))
