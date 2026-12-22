"""Переносы и отмены глазами человека: кабинет, админка, бот. §5, §8 и §9 ТЗ.

Логика проверена в test_reschedule. Здесь — что до неё вообще можно добраться
кнопками, что чужой урок не отдаётся и что репетитор решает запрос из админки
и из чата одинаково.
"""

from datetime import time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from asgiref.sync import async_to_sync
from django.contrib.staticfiles import finders
from django.urls import reverse
from django.utils import timezone, translation

from bot import albums, menu
from core import services
from core.choices import (
    Language,
    LessonStatus,
    NotificationKind,
    RequestStatus,
    Role,
)
from core.models import (
    Availability,
    Lesson,
    Notification,
    RescheduleRequest,
    User,
)
from core.tests.base import MediaTestCase, TestCase
from core.tests.factories import (
    PASSWORD,
    make_availability,
    make_lesson,
    make_student,
    make_tutor,
)
from core.tests.telegram import (
    FakeBot,
    callback_update,
    message_update,
    shared_dispatcher,
)

UTC = ZoneInfo("UTC")
STUDENT_CHAT = 100
TUTOR_CHAT = 200


def in_days(days, hour):
    return (timezone.now() + timedelta(days=days)).astimezone(UTC).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )


def window_for(moment, hour_from=9, hour_to=13):
    return make_availability(
        weekday=moment.weekday(),
        time_from=time(hour_from, 0),
        time_to=time(hour_to, 0),
    )


class CabinetLessonCardTests(TestCase):
    """Карточка урока: кнопки появляются, пока ими можно пользоваться."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone="UTC")
        self.client.force_login(self.student)
        self.lesson = make_lesson(self.student, starts_at_utc=in_days(5, 10))
        self.slot = in_days(7, 10)
        window_for(self.slot)

    def test_card_offers_to_move_and_to_cancel(self):
        response = self.client.get(reverse("lesson", args=[self.lesson.pk]))

        self.assertContains(response, "Перенести")
        self.assertContains(response, "Отменить")
        self.assertContains(response, reverse("reschedule", args=[self.lesson.pk]))

    def test_a_lesson_within_a_day_offers_nothing(self):
        soon = make_lesson(self.student, starts_at_utc=timezone.now() + timedelta(hours=3))

        response = self.client.get(reverse("lesson", args=[soon.pk]))

        self.assertNotContains(response, reverse("reschedule", args=[soon.pk]))
        self.assertContains(response, "не позже чем за сутки")

    def test_card_shows_the_pending_request(self):
        services.request_move(self.lesson, self.slot, comment="Уезжаю на сборы")

        response = self.client.get(reverse("lesson", args=[self.lesson.pk]))

        self.assertContains(response, "Ждём ответа репетитора")
        self.assertContains(response, "Уезжаю на сборы")
        self.assertNotContains(response, reverse("reschedule", args=[self.lesson.pk]))


class CabinetReschedulePageTests(TestCase):
    """Страница выбора нового времени."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone="UTC")
        self.client.force_login(self.student)
        self.lesson = make_lesson(self.student, starts_at_utc=in_days(5, 10))
        self.slot = in_days(7, 10)
        window_for(self.slot)
        self.url = reverse("reschedule", args=[self.lesson.pk])

    def test_free_slots_are_listed(self):
        response = self.client.get(self.url)

        self.assertContains(response, self.slot.isoformat())
        self.assertContains(response, "Отправить запрос")

    def test_confirm_panel_appears_with_the_choice(self):
        """Кнопка подтверждения появляется по выбору слота, а не ждёт внизу списка."""
        body = self.client.get(self.url).content.decode()

        self.assertIn('id="confirm"', body)
        # Показывает её CSS — он и есть проверяемое поведение.
        css = Path(finders.find("core/site.css")).read_text()
        self.assertIn('form.slots:has(input[name="slot"]:checked) #confirm', css)
        self.assertIn('class="slots ', body)
        self.assertLess(body.index('id="confirm"'), body.index("Отправить запрос"))

    def test_slots_stop_two_weeks_ahead(self):
        """Дальше двух недель слоты не показываем: выбирать из сотен нечего."""
        far = in_days(20, 10)
        window_for(far)

        body = self.client.get(self.url).content.decode()

        self.assertIn(self.slot.isoformat(), body)
        self.assertNotIn(far.isoformat(), body)

    def test_choosing_a_slot_creates_the_request(self):
        response = self.client.post(
            self.url, {"slot": self.slot.isoformat(), "comment": "Приболел"}
        )

        self.assertRedirects(response, reverse("lesson", args=[self.lesson.pk]))
        request = RescheduleRequest.objects.get()
        self.assertEqual(request.requested_starts_at_utc, self.slot)
        self.assertEqual(request.student_comment, "Приболел")

    def test_a_time_outside_the_offered_slots_is_refused(self):
        """Подставленное руками время до services не доходит: его нет в вариантах."""
        response = self.client.post(
            self.url, {"slot": self.slot.replace(hour=23).isoformat()}
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(RescheduleRequest.objects.exists())

    def test_empty_state_when_there_is_no_free_time(self):
        # Репетитор не открыл ни одного окна — предлагать нечего.
        Availability.objects.all().delete()

        response = self.client.get(self.url)

        self.assertContains(response, "Свободного времени")

    def test_someone_elses_lesson_gives_404(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        foreign = make_lesson(other, starts_at_utc=in_days(5, 12))

        response = self.client.get(reverse("reschedule", args=[foreign.pk]))

        self.assertEqual(response.status_code, 404)

    def test_anonymous_visitor_is_sent_to_login(self):
        self.client.logout()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])


class CabinetCancelTests(TestCase):
    """Отмена и её отмена из кабинета."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        self.student = make_student(timezone="UTC")
        self.client.force_login(self.student)
        self.lesson = make_lesson(self.student, starts_at_utc=in_days(5, 10))

    def cancel(self, **fields):
        """Пройти отмену целиком: со страницы подтверждения и с «confirm»."""
        return self.client.post(
            reverse("lesson_cancel", args=[self.lesson.pk]),
            {"confirm": "yes", **fields},
            follow=True,
        )

    def test_cancel_works_and_offers_to_undo(self):
        response = self.cancel(comment="Заболел")

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.CANCELLED)
        self.assertEqual(self.lesson.cancel_reason, "Заболел")
        self.assertContains(response, "Вернуть урок")

    def test_cancel_asks_before_doing_anything(self):
        """Отмена сразу видна репетитору, поэтому переспрашиваем — как бот."""
        response = self.client.get(reverse("lesson_cancel", args=[self.lesson.pk]))

        self.assertContains(response, "Точно отменить урок?")
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)

    def test_post_without_confirmation_changes_nothing(self):
        """Кнопка подтверждения — она же и единственный способ отменить."""
        response = self.client.post(
            reverse("lesson_cancel", args=[self.lesson.pk]), {"comment": "Заболел"}
        )

        self.assertContains(response, "Точно отменить урок?")
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)

    def test_lesson_page_leads_to_the_confirmation(self):
        response = self.client.get(reverse("lesson", args=[self.lesson.pk]))

        self.assertContains(response, reverse("lesson_cancel", args=[self.lesson.pk]))

    def test_a_lesson_that_cannot_be_cancelled_says_so(self):
        self.lesson.starts_at_utc = timezone.now() + timedelta(hours=3)
        self.lesson.save()

        response = self.client.get(reverse("lesson_cancel", args=[self.lesson.pk]))

        self.assertContains(response, "отменить уже нельзя")
        self.assertNotContains(response, "Да, отменить")

    def test_undo_puts_the_lesson_back(self):
        services.cancel_by_student(self.lesson)

        self.client.post(reverse("lesson_undo_cancel", args=[self.lesson.pk]))

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)

    def test_undo_of_a_taken_slot_is_explained(self):
        services.cancel_by_student(self.lesson)
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.lesson.starts_at_utc)

        response = self.client.post(
            reverse("lesson_undo_cancel", args=[self.lesson.pk]), follow=True
        )

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.CANCELLED)
        self.assertContains(response, "Вернуть урок уже нельзя")

    def test_cancelled_lesson_stays_reachable_from_the_schedule(self):
        """В расписании отменённого урока нет, но вернуть его должно быть откуда."""
        services.cancel_by_student(self.lesson)

        response = self.client.get(reverse("schedule"))

        self.assertContains(response, "Отменённые уроки")
        self.assertContains(response, reverse("lesson", args=[self.lesson.pk]))

    def test_a_lesson_that_cannot_come_back_is_not_listed(self):
        services.cancel_by_student(self.lesson)
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.lesson.starts_at_utc)

        response = self.client.get(reverse("schedule"))

        self.assertNotContains(response, "Отменённые уроки")

    def test_someone_elses_lesson_gives_404(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        foreign = make_lesson(other, starts_at_utc=in_days(5, 12))

        response = self.client.post(
            reverse("lesson_cancel", args=[foreign.pk]), {"confirm": "yes"}
        )

        self.assertEqual(response.status_code, 404)
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, LessonStatus.PLANNED)

    def test_someone_elses_confirmation_page_gives_404_too(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        foreign = make_lesson(other, starts_at_utc=in_days(5, 12))

        response = self.client.get(reverse("lesson_cancel", args=[foreign.pk]))

        self.assertEqual(response.status_code, 404)


class AdminResolveTests(TestCase):
    """Решение запроса и массовая отмена из админки. §8 ТЗ."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="UTC")
        # Админка требует staff-доступа: у репетитора он есть, у ученика нет.
        User.objects.filter(pk=self.tutor.pk).update(is_staff=True, is_superuser=True)
        self.client.login(email=self.tutor.email, password=PASSWORD)
        self.student = make_student(timezone="UTC")
        self.lesson = make_lesson(self.student, starts_at_utc=in_days(5, 10))
        self.slot = in_days(7, 10)
        window_for(self.slot)
        self.request = services.request_move(self.lesson, self.slot, comment="Прошу")
        self.url = reverse(
            "admin:core_reschedulerequest_resolve", args=[self.request.pk]
        )

    def test_page_shows_what_is_asked(self):
        response = self.client.get(self.url)

        self.assertContains(response, self.student.full_name)
        self.assertContains(response, "Прошу")
        self.assertContains(response, "Подтвердить")

    def test_approve_moves_the_lesson(self):
        self.client.post(self.url, {"approve": "1", "comment": ""})

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.MOVED)
        self.assertTrue(
            Lesson.objects.filter(
                starts_at_utc=self.slot, status=LessonStatus.PLANNED
            ).exists()
        )

    def test_reject_keeps_the_lesson_and_carries_the_comment(self):
        self.client.post(self.url, {"reject": "1", "comment": "Занят в это время"})

        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.REJECTED)
        self.assertEqual(self.request.tutor_comment, "Занят в это время")

    def test_a_taken_slot_is_explained_instead_of_crashing(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.slot)

        response = self.client.post(self.url, {"approve": "1"}, follow=True)

        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.PENDING)
        self.assertContains(response, "уже занято")

    def test_cancel_day_asks_first_and_then_cancels_everything(self):
        day = in_days(3, 10)
        mine = make_lesson(self.student, starts_at_utc=day)
        other = make_student(email="boris@test.local", timezone="UTC")
        theirs = make_lesson(other, starts_at_utc=day.replace(hour=12))
        url = reverse("admin:core_lesson_changelist")

        preview = self.client.post(
            url, {"action": "cancel_day", "_selected_action": [str(mine.pk)]}
        )
        self.assertContains(preview, other.full_name, msg_prefix="сначала показываем, кого заденет")

        self.client.post(
            url,
            {
                "action": "cancel_day",
                "_selected_action": [str(mine.pk)],
                "confirm": "1",
                "reason": "Уезжаю",
            },
        )

        for lesson in (mine, theirs):
            lesson.refresh_from_db()
            self.assertEqual(lesson.status, LessonStatus.CANCELLED)
            self.assertEqual(lesson.cancelled_by, Role.TUTOR)
            self.assertEqual(lesson.cancel_reason, "Уезжаю")

    def test_cancel_week_covers_the_whole_week(self):
        day = in_days(10, 10)
        monday = day - timedelta(days=day.weekday())
        first = make_lesson(self.student, starts_at_utc=monday)
        last = make_lesson(self.student, starts_at_utc=monday + timedelta(days=6))

        self.client.post(
            reverse("admin:core_lesson_changelist"),
            {
                "action": "cancel_week",
                "_selected_action": [str(first.pk)],
                "confirm": "1",
                "reason": "",
            },
        )

        for lesson in (first, last):
            lesson.refresh_from_db()
            self.assertEqual(lesson.status, LessonStatus.CANCELLED)


class BotRescheduleTests(MediaTestCase):
    """Перенос и отмена прямо в чате. §9 ТЗ."""

    def setUp(self):
        super().setUp()
        original = albums.COLLECT_DELAY
        albums.COLLECT_DELAY = 0.05
        self.addCleanup(setattr, albums, "COLLECT_DELAY", original)

        self.dispatcher = shared_dispatcher()
        self.bot = FakeBot()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT, timezone="UTC")
        self.student = make_student(
            telegram_id=STUDENT_CHAT, timezone="UTC", language=Language.RU
        )
        self.lesson = make_lesson(self.student, starts_at_utc=in_days(5, 10))
        self.slot = in_days(7, 10)
        window_for(self.slot)

    def feed(self, update):
        return async_to_sync(self.dispatcher.feed_update)(self.bot, update)

    def press(self, source, telegram_id=STUDENT_CHAT):
        with translation.override(Language.RU):
            return self.feed(
                message_update(
                    text=menu.label(source), telegram_id=telegram_id, chat_id=telegram_id
                )
            )

    @property
    def last_markup(self):
        """Кнопки под последним отправленным сообщением."""
        markup = self.bot.calls[-1].reply_markup
        return [] if markup is None else markup.inline_keyboard

    def callbacks(self):
        return [
            button.callback_data for row in self.last_markup for button in row
        ]

    def slot_button(self):
        """Кнопка нужного слота среди предложенных."""
        return next(
            data
            for data in self.callbacks()
            if data.startswith("resched:slot:") and self.slot.isoformat() in data
        )

    def test_schedule_offers_to_change_a_lesson(self):
        self.press(menu.SCHEDULE)

        self.assertIn(f"resched:pick:{self.lesson.pk}", self.callbacks())

    def test_a_lesson_within_a_day_gets_no_button(self):
        self.lesson.starts_at_utc = timezone.now() + timedelta(hours=3)
        self.lesson.save()

        self.press(menu.SCHEDULE)

        self.assertEqual(self.callbacks(), [])

    def test_full_move_flow_creates_the_request(self):
        self.feed(callback_update(f"resched:pick:{self.lesson.pk}"))
        self.assertIn(f"resched:move:{self.lesson.pk}", self.callbacks())

        self.feed(callback_update(f"resched:move:{self.lesson.pk}"))
        slot_button = self.slot_button()

        self.feed(callback_update(slot_button))
        self.feed(message_update(text="Уезжаю на олимпиаду"))

        request = RescheduleRequest.objects.get()
        self.assertEqual(request.requested_starts_at_utc, self.slot)
        self.assertEqual(request.student_comment, "Уезжаю на олимпиаду")
        self.assertIn("Запрос отправлен", self.bot.last_text)

    def test_move_without_a_comment(self):
        self.feed(callback_update(f"resched:move:{self.lesson.pk}"))
        self.feed(callback_update(self.slot_button()))
        self.feed(callback_update("resched:nocomment"))

        request = RescheduleRequest.objects.get()
        self.assertEqual(request.student_comment, "")

    def test_cancel_asks_first_then_asks_why_and_only_then_cancels(self):
        self.feed(callback_update(f"resched:cancel:{self.lesson.pk}"))
        self.assertIn("Точно отменить", self.bot.last_text)

        self.feed(callback_update(f"resched:cancelok:{self.lesson.pk}"))
        self.assertIn("Что случилось", self.bot.last_text)
        self.lesson.refresh_from_db()
        self.assertEqual(
            self.lesson.status, LessonStatus.PLANNED, "до причины ничего не отменяем"
        )

        self.feed(message_update(text="Заболел"))

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.CANCELLED)
        self.assertEqual(self.lesson.cancel_reason, "Заболел")
        self.assertIn(f"resched:undo:{self.lesson.pk}", self.callbacks())

    def test_the_reason_reaches_the_tutor(self):
        """Кабинет причину спрашивает и передаёт — бот обязан так же."""
        self.feed(callback_update(f"resched:cancelok:{self.lesson.pk}"))
        self.feed(message_update(text="Уезжаю к бабушке"))

        request = RescheduleRequest.objects.get()
        self.assertEqual(request.student_comment, "Уезжаю к бабушке")
        notification = Notification.objects.get(
            kind=NotificationKind.RESCHEDULE_REQUEST
        )
        self.assertEqual(notification.user, self.tutor)
        self.assertIn("Уезжаю к бабушке", notification.text)

    def test_cancel_without_a_reason(self):
        """Причина необязательна — ровно как комментарий к переносу."""
        self.feed(callback_update(f"resched:cancelok:{self.lesson.pk}"))
        self.feed(callback_update("resched:nocomment"))

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.CANCELLED)
        self.assertEqual(self.lesson.cancel_reason, "")

    def test_undo_from_the_chat(self):
        services.cancel_by_student(self.lesson)

        self.press(menu.SCHEDULE)
        self.assertIn(f"resched:undo:{self.lesson.pk}", self.callbacks())

        self.feed(callback_update(f"resched:undo:{self.lesson.pk}"))

        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)

    def test_someone_elses_lesson_is_not_touched(self):
        other = make_student(email="boris@test.local", timezone="UTC")
        foreign = make_lesson(other, starts_at_utc=in_days(5, 12))

        self.feed(callback_update(f"resched:cancelok:{foreign.pk}"))

        foreign.refresh_from_db()
        self.assertEqual(foreign.status, LessonStatus.PLANNED)
        # Про причину чужого урока даже не спрашиваем: разговор всё равно
        # кончился бы ничем.
        self.assertIn("Не нашёл", self.bot.last_text)

    def test_tutor_approves_from_the_chat(self):
        request = services.request_move(self.lesson, self.slot)

        self.feed(
            callback_update(f"resched:ok:{request.pk}", telegram_id=TUTOR_CHAT, chat_id=TUTOR_CHAT)
        )

        self.lesson.refresh_from_db()
        request.refresh_from_db()
        self.assertEqual(self.lesson.status, LessonStatus.MOVED)
        self.assertEqual(request.status, RequestStatus.APPROVED)
        self.assertIn("подтверждён", self.bot.last_text)

    def test_tutor_rejects_with_a_comment(self):
        request = services.request_move(self.lesson, self.slot)

        self.feed(
            callback_update(f"resched:no:{request.pk}", telegram_id=TUTOR_CHAT, chat_id=TUTOR_CHAT)
        )
        self.feed(
            message_update(
                text="В это время не могу", telegram_id=TUTOR_CHAT, chat_id=TUTOR_CHAT
            )
        )

        request.refresh_from_db()
        self.lesson.refresh_from_db()
        self.assertEqual(request.status, RequestStatus.REJECTED)
        self.assertEqual(request.tutor_comment, "В это время не могу")
        self.assertEqual(self.lesson.status, LessonStatus.PLANNED)

    def test_an_already_resolved_request_is_explained(self):
        request = services.request_move(self.lesson, self.slot)
        services.resolve_reschedule(request, approved=False)

        self.feed(
            callback_update(f"resched:ok:{request.pk}", telegram_id=TUTOR_CHAT, chat_id=TUTOR_CHAT)
        )

        self.assertIn("уже решён", self.bot.last_text)

    def test_a_taken_slot_is_explained_to_the_tutor(self):
        request = services.request_move(self.lesson, self.slot)
        other = make_student(email="boris@test.local", timezone="UTC")
        make_lesson(other, starts_at_utc=self.slot)

        self.feed(
            callback_update(f"resched:ok:{request.pk}", telegram_id=TUTOR_CHAT, chat_id=TUTOR_CHAT)
        )

        request.refresh_from_db()
        self.assertEqual(request.status, RequestStatus.PENDING)
        self.assertIn("занято", self.bot.last_text)
