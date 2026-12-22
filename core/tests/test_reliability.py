"""Что происходит, когда что-то идёт не так.

Телеграм не отвечает, пароль забыт, код подбирают, урок отменяют дважды, сайт
или бот падает. Во всех случаях человек должен узнать, что случилось, а его
работа — остаться целой.
"""

import asyncio
import logging
import re
import urllib.error
from datetime import timedelta
from io import BytesIO, StringIO
from unittest import mock
from urllib.parse import urlsplit

from asgiref.sync import async_to_sync
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation

from bot import drafts, menu
from bot.handlers.feedback import resume_drafts
from core import alerts, services, telegram
from core.choices import (
    ActionKind,
    Language,
    LessonStatus,
    NotificationKind,
    NotificationStatus,
    RequestStatus,
    Role,
)
from core.models import (
    Attachment,
    BotDraft,
    GalleryPhoto,
    LoginAttempt,
    Message,
    Notification,
)
from core.tests.base import MediaTestCase, TestCase
from core.tests.factories import (
    PASSWORD,
    make_hold,
    make_homework,
    make_lesson,
    make_photo_with_gps,
    make_student,
    make_tutor,
    make_upload,
)
from core.tests.telegram import callback_update, make_photo, message_update
from core.tests.test_bot import STUDENT_CHAT, TUTOR_CHAT, BotTestCase

NEW_PASSWORD = "sovsem-drugoi-parol-42"


def refusal(text="", chat_gone=False, refused=False):
    error = telegram.SendError(text or "Forbidden: bot was blocked by the user")
    error.chat_gone = chat_gone
    error.refused = refused
    return lambda *args, **kwargs: error


def offline(*args, **kwargs):
    return "timed out"


def delivered(*args, **kwargs):
    return ""


# --- 1. Уведомления ----------------------------------------------------------


class TelegramAnswerTests(TestCase):
    """По ответу телеграма понятно, есть ли смысл повторять."""

    def answer(self, code, description):
        body = BytesIO(f'{{"ok": false, "description": "{description}"}}'.encode())
        error = urllib.error.HTTPError("https://x", code, "x", {}, body)
        with (
            override_settings(TELEGRAM_BOT_TOKEN="42:X"),
            mock.patch("urllib.request.urlopen", side_effect=error),
        ):
            return telegram.send_message(1, "текст")

    def test_blocked_bot_and_deleted_chat_are_final(self):
        self.assertTrue(self.answer(403, "Forbidden: bot was blocked").chat_gone)
        self.assertTrue(self.answer(400, "Bad Request: chat not found").chat_gone)

    def test_bad_text_does_not_mean_a_dead_chat(self):
        error = self.answer(400, "Bad Request: message is too long")
        self.assertTrue(error.refused)
        self.assertFalse(error.chat_gone)

    def test_overload_is_temporary(self):
        for code in (401, 429, 502):
            error = self.answer(code, "позже")
            self.assertFalse(error.chat_gone or error.refused, code)
            self.assertEqual(error, "позже")


class DeliveryTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(telegram_id=STUDENT_CHAT)

    def put(self, key="message:1", kind=NotificationKind.THREAD_REPLY, user=None):
        return services.enqueue(user or self.student, kind, key, "Текст")

    def test_long_outage_does_not_lose_the_notification(self):
        """Полдня без связи. Раньше сдавались через двадцать пять минут."""
        item = self.put()
        start = timezone.now()
        # Заход cron каждые пять минут, и так двенадцать часов подряд.
        for minutes in range(0, 12 * 60, 5):
            moment = start + timedelta(minutes=minutes)
            with mock.patch("django.utils.timezone.now", return_value=moment):
                services.deliver_pending(offline)
        item.refresh_from_db()
        self.assertEqual(item.status, NotificationStatus.PENDING)

        services.deliver_pending(delivered, now=moment + timedelta(hours=2))
        item.refresh_from_db()
        self.assertEqual(item.status, NotificationStatus.SENT)

    def test_pauses_between_attempts_grow(self):
        item = self.put()
        pauses = []
        for _ in range(6):
            before = timezone.now()
            services.deliver_pending(offline, now=before + timedelta(hours=2))
            item.refresh_from_db()
            pauses.append(round((item.send_after - before).total_seconds() / 60))
        self.assertEqual(pauses, [1, 5, 15, 60, 60, 60])

    def test_blocked_bot_moves_everything_to_the_cabinet(self):
        self.put("message:1")
        self.put("message:2")
        services.deliver_pending(refusal(chat_gone=True))

        self.student.refresh_from_db()
        self.assertIsNone(self.student.telegram_id)
        shown = services.cabinet_notifications(self.student)
        self.assertEqual([item.text for item in shown][:2], ["Текст", "Текст"])

        # И отдельно сказали, почему в чат больше ничего не приходит.
        services.deliver_pending(delivered)
        self.client.force_login(self.student)
        response = self.client.get(reverse("cabinet"))
        self.assertContains(response, "Telegram отключился")

    def test_refused_message_keeps_the_chat(self):
        item = self.put()
        services.deliver_pending(refusal("too long", refused=True))
        item.refresh_from_db()
        self.student.refresh_from_db()
        self.assertEqual(item.status, NotificationStatus.CABINET)
        self.assertEqual(self.student.telegram_id, STUDENT_CHAT)

    def test_late_reminder_is_not_sent(self):
        lesson = make_lesson(
            self.student, starts_at_utc=timezone.now() - timedelta(minutes=5)
        )
        cancelled = make_lesson(self.student, status=LessonStatus.CANCELLED)
        homework = make_homework(
            self.student, due_at_utc=timezone.now() - timedelta(minutes=5)
        )
        self.put(f"lesson-soon:{lesson.pk}", NotificationKind.LESSON_SOON)
        self.put(f"lesson-24h:{cancelled.pk}", NotificationKind.LESSON_TOMORROW)
        self.put(f"homework-due:{homework.pk}", NotificationKind.HOMEWORK_DUE)
        self.put("digest:2020-01-01", NotificationKind.DAILY_DIGEST, self.tutor)
        sent = []

        stats = services.deliver_pending(lambda *args: sent.append(args) or "")

        self.assertEqual(sent, [])
        self.assertEqual(stats["failed"], 4)

    def test_reminder_in_time_is_sent(self):
        lesson = make_lesson(
            self.student, starts_at_utc=timezone.now() + timedelta(minutes=40)
        )
        self.put(f"lesson-soon:{lesson.pk}", NotificationKind.LESSON_SOON)
        self.assertEqual(services.deliver_pending(delivered)["sent"], 1)

    def test_tutor_sees_undelivered_on_the_home_page(self):
        self.tutor.telegram_id = None
        self.tutor.save()
        services.enqueue(self.tutor, NotificationKind.NEW_LEAD, "lead:1", "Новая заявка")
        services.deliver_pending(delivered)

        self.client.force_login(self.tutor)
        self.assertContains(self.client.get(reverse("tutor_home")), "Новая заявка")
        self.assertNotContains(self.client.get(reverse("tutor_home")), "Новая заявка")

    def test_broken_reminders_do_not_stop_the_queue(self):
        item = self.put()
        with (
            mock.patch.object(services, "enqueue_due_reminders", side_effect=ValueError),
            mock.patch.object(telegram, "send_message", delivered),
            self.assertLogs("core", "ERROR"),
        ):
            call_command("send_notifications", stdout=StringIO())
        item.refresh_from_db()
        self.assertEqual(item.status, NotificationStatus.SENT)


# --- 2. Пароль ---------------------------------------------------------------


class ForgottenPasswordTests(BotTestCase):
    def ask_for_link(self, text="/password"):
        self.feed(message_update(text=text))
        found = re.search(r"https?://\S+", self.bot.last_text)
        self.assertIsNotNone(found, self.bot.last_text)
        return urlsplit(found.group()).path

    def set_password(self, path):
        form = self.client.get(path, follow=True)
        return self.client.post(
            form.request["PATH_INFO"],
            {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
            follow=True,
        )

    def test_student_sets_a_new_password_through_the_bot(self):
        self.student.must_change_password = True
        self.student.save()
        LoginAttempt.objects.create(ip="1.1.1.1", email=self.student.email)

        response = self.set_password(self.ask_for_link())

        self.assertContains(response, "Пароль изменён")
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(NEW_PASSWORD))
        self.assertFalse(self.student.must_change_password)
        self.assertFalse(LoginAttempt.objects.filter(email=self.student.email).exists())

    def test_button_on_the_login_page_leads_to_the_same_link(self):
        with override_settings(TELEGRAM_BOT_USERNAME="tutor_bot"):
            page = self.client.get(reverse("login"))
        self.assertContains(page, "https://t.me/tutor_bot?start=password")
        self.ask_for_link("/start password")

    def test_link_works_once(self):
        path = self.ask_for_link()
        self.set_password(path)
        self.assertContains(self.client.get(path, follow=True), "Ссылка уже не работает")

    def test_link_dies_in_fifteen_minutes(self):
        path = self.ask_for_link()
        later = default_token_generator._now() + timedelta(minutes=16)
        with mock.patch.object(default_token_generator, "_now", return_value=later):
            page = self.client.get(path, follow=True)
        self.assertContains(page, "Ссылка уже не работает")

    def test_archived_student_gets_nothing(self):
        path = self.ask_for_link()
        services.archive_student(self.student)
        self.assertContains(self.client.get(path, follow=True), "Ссылка уже не работает")

    def test_unknown_chat_is_sent_to_the_tutor(self):
        self.feed(message_update(text="/password", telegram_id=999, chat_id=999))
        self.assertIn("Напишите репетитору", self.bot.last_text)
        self.assertNotIn("http", self.bot.last_text)

    def test_link_is_never_shown_in_a_group(self):
        update = message_update(text="/password")
        group = update.message.chat.model_copy(update={"type": "group"})
        message = update.message.model_copy(update={"chat": group})
        self.feed(update.model_copy(update={"message": message}))
        self.assertNotIn("http", self.bot.last_text)


class NewPasswordFromTutorTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.student = make_student()

    def url(self):
        return reverse("tutor_student_password", args=[self.student.pk])

    def test_tutor_issues_a_password_from_the_card(self):
        self.client.force_login(self.tutor)
        card = reverse("tutor_student", args=[self.student.pk])
        self.assertContains(self.client.get(card), self.url())

        page = self.client.post(self.url(), follow=True)

        password = re.search(
            rf"{re.escape(self.student.email)}: (\w+)", page.content.decode()
        ).group(1)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(password))
        self.assertFalse(self.student.check_password(PASSWORD))
        self.assertTrue(self.student.must_change_password)
        # Второй раз не показываем, и в куки браузера он не попадает.
        self.assertNotContains(self.client.get(card), password)
        self.assertNotIn("messages", self.client.cookies)

    def test_student_cannot_issue_passwords(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(self.url()).status_code, 404)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(PASSWORD))

    def test_link_does_not_change_the_password(self):
        self.client.force_login(self.tutor)
        self.assertEqual(self.client.get(self.url()).status_code, 405)

    def test_admin_action_skips_the_tutor(self):
        self.client.force_login(self.tutor)
        self.client.post(
            reverse("admin:core_user_changelist"),
            {
                "action": "new_password",
                "_selected_action": [self.tutor.pk, self.student.pk],
            },
        )
        self.tutor.refresh_from_db()
        self.student.refresh_from_db()
        self.assertTrue(self.tutor.check_password(PASSWORD))
        self.assertFalse(self.student.check_password(PASSWORD))


# --- 3. Привязка бота --------------------------------------------------------


class LinkCodeGuessingTests(TestCase):
    def test_sixth_wrong_code_locks_even_the_right_one(self):
        student = make_student()
        code = services.issue_telegram_code(student).code
        self.assertEqual(len(code), 8)
        for _ in range(5):
            with self.assertRaises(services.TelegramLinkError):
                services.link_telegram("XXXXXXXX", 777)

        with self.assertRaisesMessage(services.TelegramLinkError, "Слишком много"):
            services.link_telegram(code, 777)
        # Остальные чаты чужой перебор не задевает.
        self.assertEqual(services.link_telegram(code, 888), student)
        self.assertEqual(services.action_count(ActionKind.TELEGRAM_CODE, 888), 0)


# --- 4. Фото -----------------------------------------------------------------


class SitePhotoTests(MediaTestCase):
    def test_gallery_photo_is_saved_without_the_place(self):
        self.client.force_login(make_tutor(is_staff=True, is_superuser=True))
        content = make_photo_with_gps()
        self.assertIn(b"secret-place", content)
        response = self.client.post(
            reverse("admin:core_galleryphoto_add"),
            {"image": SimpleUploadedFile("me.jpg", content), "order": 0},
        )
        self.assertEqual(response.status_code, 302)
        saved = GalleryPhoto.objects.get().image.read()
        self.assertNotIn(b"secret-place", saved)
        self.assertNotIn(b"Exif", saved)


# --- 5. Уроки ----------------------------------------------------------------


class LessonStateTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.student = make_student()
        self.past = make_lesson(
            self.student, starts_at_utc=timezone.now() - timedelta(hours=2)
        )
        self.future = make_lesson(self.student)

    def test_done_lesson_cannot_be_cancelled(self):
        services.mark_lesson_done(self.past)
        with self.assertRaises(ValidationError):
            services.cancel_lesson(self.past, by=Role.TUTOR)
        self.past.refresh_from_db()
        self.assertEqual(self.past.status, LessonStatus.DONE)
        self.assertFalse(Notification.objects.exists(), "ученику ушла лишняя отмена")

    def test_stale_page_does_not_overwrite_the_status(self):
        """Урок открыт в двух вкладках: в одной отменили, в другой провели."""
        stale = type(self.past).objects.get(pk=self.past.pk)
        services.cancel_lesson(self.past, by=Role.TUTOR)
        with self.assertRaises(ValidationError):
            services.mark_lesson_done(stale)
        self.student.student_profile.refresh_from_db()
        self.assertEqual(self.student.student_profile.lessons_done_count, 0)

    def test_future_lesson_is_not_done_yet(self):
        with self.assertRaises(ValidationError):
            services.mark_lesson_done(self.future)
        self.client.force_login(self.tutor)
        done = reverse("tutor_lesson_done", args=[self.future.pk])
        card = reverse("tutor_lesson", args=[self.future.pk])
        self.assertNotContains(self.client.get(card), done)
        self.assertContains(self.client.post(done, follow=True), "ещё не начался")

    def test_cancelling_closes_the_request_and_frees_the_slot(self):
        request = make_hold(self.future, timezone.now() + timedelta(days=5))
        services.cancel_lesson(self.future, by=Role.TUTOR)
        request.refresh_from_db()
        self.assertEqual(request.status, RequestStatus.REJECTED)
        self.assertIsNone(request.hold_until)
        self.assertFalse(services.pending_requests().exists())

    def test_moving_and_finishing_close_the_request_too(self):
        moved = make_hold(self.future, timezone.now() + timedelta(days=5))
        done = make_hold(self.past, timezone.now() + timedelta(days=6))
        services.move_lesson_by_tutor(self.future, timezone.now() + timedelta(days=8))
        services.mark_lesson_done(self.past)
        for request in (moved, done):
            request.refresh_from_db()
            self.assertEqual(request.status, RequestStatus.REJECTED)

    def test_approved_move_stays_approved(self):
        """Урок ушёл из расписания из-за самого запроса — отклонять его нельзя."""
        wanted = timezone.now() + timedelta(days=5)
        request = make_hold(self.future, wanted)
        with mock.patch.object(services, "slot_is_free", return_value=True):
            services.resolve_reschedule(request, approved=True)
        request.refresh_from_db()
        self.assertEqual(request.status, RequestStatus.APPROVED)

    def test_admin_names_the_lessons_it_refused(self):
        self.client.force_login(self.tutor)
        response = self.client.post(
            reverse("admin:core_lesson_changelist"),
            {
                "action": "mark_done",
                "_selected_action": [self.past.pk, self.future.pk],
            },
            follow=True,
        )
        self.assertContains(response, "Проведено: 1")
        self.assertContains(response, "ещё не начался")


# --- 6. Сбои -----------------------------------------------------------------


@override_settings(ERROR_ALERTS=True)
class FailureAlertTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)

    def alerts(self):
        return Notification.objects.filter(kind=NotificationKind.SITE_ERROR)

    def test_broken_page_reaches_the_tutor(self):
        self.client.raise_request_exception = False
        with mock.patch("core.views.landing.render", side_effect=KeyError("anna@x.ru")):
            for _ in range(3):
                self.assertEqual(self.client.get(reverse("index")).status_code, 500)

        alert = self.alerts().get()  # три падения — одно сообщение
        self.assertEqual(alert.user, self.tutor)
        self.assertIn("KeyError", alert.text)
        self.assertIn(reverse("index"), alert.text)
        self.assertNotIn("anna@x.ru", alert.text, "личные данные из текста ошибки")

    def test_different_failures_are_capped(self):
        for number in range(services.FAILURES_PER_HOUR + 5):
            alerts.notify_tutor(f"Сбой {number}")
        self.assertEqual(self.alerts().count(), services.FAILURES_PER_HOUR)

    def test_same_failure_is_reported_again_later(self):
        now = timezone.now()
        services.report_failure("Сбой", now=now)
        services.report_failure("Сбой", now=now + timedelta(hours=2))
        self.assertEqual(self.alerts().count(), 2)

    def test_no_tutor_does_not_loop(self):
        """Без репетитора get_tutor сам пишет ошибку — по кругу ходить нельзя."""
        self.tutor.delete()
        with self.assertLogs("core.services", "ERROR"):
            logging.getLogger("core").error("Сбой")
        self.assertFalse(self.alerts().exists())

    def test_failed_night_task_reaches_the_tutor(self):
        with (
            mock.patch.object(
                services, "purge_login_attempts", side_effect=RuntimeError("x")
            ),
            self.assertRaises(CommandError),
        ):
            call_command("run_task", "purge_login_attempts", stdout=StringIO())
        self.assertIn("purge_login_attempts", self.alerts().get().text)

    @override_settings(ERROR_ALERTS=False)
    def test_development_stays_quiet(self):
        logging.getLogger("core").error("Сбой")
        self.assertFalse(self.alerts().exists())


class HealthTests(TestCase):
    def test_health_follows_the_queue(self):
        student = make_student(telegram_id=STUDENT_CHAT)
        self.assertEqual(self.client.get("/health/").status_code, 200)

        services.enqueue(
            student,
            NotificationKind.THREAD_REPLY,
            "message:1",
            "Ответ",
            send_after=timezone.now() - timedelta(minutes=40),
        )
        self.assertEqual(self.client.get("/health/").status_code, 503)

        services.deliver_pending(delivered)
        self.assertEqual(self.client.get("/health/").status_code, 200)

    @override_settings(SECURE_SSL_REDIRECT=True, SECURE_REDIRECT_EXEMPT=[r"^health/$"])
    def test_health_answers_inside_the_server(self):
        self.assertEqual(self.client.get("/health/").status_code, 200)


class BotFailureTests(BotTestCase):
    @override_settings(ERROR_ALERTS=True)
    def test_person_gets_an_answer_and_the_tutor_a_notice(self):
        with (
            mock.patch.object(services, "upcoming_lessons", side_effect=KeyError("x")),
            self.assertLogs("bot.errors", "ERROR") as logs,
        ):
            self.press(menu.SCHEDULE)

        self.assertIn("Что-то сломалось", self.bot.texts_to(STUDENT_CHAT)[-1])
        self.assertIn("KeyError", logs.output[0])
        alert = Notification.objects.get(kind=NotificationKind.SITE_ERROR)
        self.assertEqual(alert.user, self.tutor)


class DraftSurvivesTests(BotTestCase):
    """Черновик лежит в базе, поэтому перезапуск бота его не теряет."""

    def collect(self):
        self.press(menu.SEND)
        self.feed(message_update(photo=make_photo(), caption="Работа"))

    def restart(self):
        """Новый процесс: ни таймеров, ни состояний, только база."""
        drafts.forget_all()
        drafts.arm = self.real_arm
        original = drafts.AUTO_SEND_DELAY
        drafts.AUTO_SEND_DELAY = 0.05
        self.addCleanup(setattr, drafts, "AUTO_SEND_DELAY", original)

        async def run():
            await resume_drafts(self.bot)
            await asyncio.sleep(0.5)

        async_to_sync(run)()

    def test_work_leaves_after_the_restart(self):
        self.collect()
        self.assertFalse(Message.objects.exists())

        self.restart()

        message = Message.objects.get()
        self.assertEqual(message.text, "Работа")
        attachment = message.attachments.get()
        self.assertTrue(attachment.file.storage.exists(attachment.file.name))
        self.assertFalse(BotDraft.objects.exists())
        self.assertIn("отправил репетитору", self.bot.last_text)

    def test_work_leaves_even_if_telegram_was_unlinked(self):
        self.collect()
        services.unlink_telegram(self.student)
        self.restart()
        self.assertEqual(Message.objects.get().text, "Работа")

    def test_limit_keeps_the_draft(self):
        """Слишком часто — отказ, но присланное остаётся до следующей попытки."""
        self.collect()
        with mock.patch.object(services, "is_action_throttled", return_value=True):
            self.submit_draft()
        self.assertIn("Присланное сохранил", self.bot.last_text)
        self.assertFalse(Message.objects.exists())
        self.assertEqual(Attachment.objects.count(), 1)

        self.submit_draft()
        self.assertEqual(Message.objects.get().attachments.count(), 1)

    def test_one_bad_page_does_not_spoil_the_rest(self):
        state = services.add_to_draft(
            self.student,
            files=[make_upload("a.jpg"), SimpleUploadedFile("b.exe", b"MZ")],
        )
        self.assertEqual((state.files, len(state.refused)), (1, 1))

    def test_foreign_homework_is_not_taken(self):
        alien = make_homework(make_student(email="other@test.local"))
        services.add_to_draft(self.student, text="работа", homework_id=alien.pk)
        self.assertIsNone(services.send_draft(self.student).homework)

    def test_archiving_removes_the_draft_with_its_files(self):
        self.collect()
        name = Attachment.objects.get().file.name
        storage = Attachment.objects.get().file.storage
        with self.captureOnCommitCallbacks(execute=True):
            services.archive_student(self.student)
        self.assertFalse(BotDraft.objects.exists())
        self.assertFalse(storage.exists(name))

    def test_draft_file_is_closed_to_students(self):
        self.collect()
        attachment = Attachment.objects.get()
        stranger = make_student(email="other@test.local")
        self.assertFalse(services.can_read_attachment(stranger, attachment))

    def test_repeated_tap_does_not_scare_the_person(self):
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.types import CallbackQuery

        error = TelegramBadRequest(method=None, message="message is not modified")
        with (
            mock.patch.object(CallbackQuery, "answer", side_effect=error),
            translation.override(Language.RU),
        ):
            self.feed(callback_update("draft:send"))
        self.assertNotIn("Что-то сломалось", " ".join(self.bot.texts))
