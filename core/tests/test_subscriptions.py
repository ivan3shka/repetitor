"""Абонементы: какие уроки считаются, а какие нет. §17 ТЗ."""

from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone, translation

from core import services
from core.choices import LessonStatus, Role
from core.models import Lesson, Subscription
from core.tests.base import TestCase
from core.tests.factories import make_lesson, make_student, make_tutor

NOW = datetime(2027, 3, 31, 15, 0, tzinfo=dt_timezone.utc)


def on(day, hour=15, month=3):
    return datetime(2027, month, day, hour, 0, tzinfo=dt_timezone.utc)


class SubscriptionCase(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(timezone="America/Argentina/Buenos_Aires")
        self.student = make_student(timezone="Europe/Moscow")

    def done(self, *days, student=None):
        return [
            make_lesson(
                student or self.student,
                starts_at_utc=on(day),
                status=LessonStatus.DONE,
            )
            for day in days
        ]

    def pay(self, lessons=8, day=1, next_payment_on=None, student=None):
        return services.save_subscription(
            student or self.student, lessons, date(2027, 3, day), next_payment_on
        )

    def balance(self, now=NOW):
        return services.subscription_balance(self.student, now=now)

    def assertBalance(self, used, paid, left, extra=0, now=NOW):
        balance = self.balance(now)
        self.assertEqual(
            (balance.used, balance.paid, balance.left, len(balance.extra)),
            (used, paid, left, extra),
        )


class CountingTests(SubscriptionCase):
    def test_no_subscription_means_no_balance(self):
        self.done(2)
        self.assertIsNone(self.balance())

    def test_counts_done_lessons(self):
        self.pay(8)
        self.done(2, 4, 9)
        self.assertBalance(used=3, paid=8, left=5)

    def test_other_statuses_are_not_counted(self):
        self.pay(8)
        for status in (
            LessonStatus.PLANNED,
            LessonStatus.CANCELLED,
            LessonStatus.MOVED,
        ):
            make_lesson(self.student, starts_at_utc=on(3), status=status)
        self.assertBalance(used=0, paid=8, left=8)

    def test_someone_elses_lessons_are_not_counted(self):
        other = make_student(email="other@test.local")
        self.pay(8)
        self.pay(4, student=other)
        self.done(2, 3, student=other)
        self.assertBalance(used=0, paid=8, left=8)
        self.assertEqual(services.subscription_balance(other, now=NOW).left, 2)

    def test_lessons_before_the_start_are_not_counted(self):
        """Бесплатное первое занятие прошло до оплаты."""
        self.done(3)
        self.pay(8, day=4)
        self.done(4, 5)
        self.assertBalance(used=2, paid=8, left=6)

    def test_day_is_taken_from_the_tutor_calendar(self):
        """01:00 UTC 10 марта в Буэнос-Айресе — ещё вечер 9 марта."""
        make_lesson(
            self.student, starts_at_utc=on(10, hour=1), status=LessonStatus.DONE
        )
        subscription = self.pay(8, day=10)
        self.assertBalance(used=0, paid=8, left=8)

        services.save_subscription(
            self.student, 8, date(2027, 3, 9), subscription=subscription
        )
        self.assertBalance(used=1, paid=8, left=7)

    def test_moved_lesson_is_counted_once(self):
        self.pay(8)
        lesson = make_lesson(self.student, starts_at_utc=on(5))
        moved = services.move_lesson_by_tutor(lesson, on(6), now=on(1))
        services.mark_lesson_done(moved, now=on(7))
        self.assertBalance(used=1, paid=8, left=7)

    def test_marking_twice_counts_once(self):
        self.pay(8)
        lesson = make_lesson(self.student, starts_at_utc=on(5))
        services.mark_lesson_done(lesson, now=on(7))
        services.mark_lesson_done(Lesson.objects.get(pk=lesson.pk), now=on(7))
        self.assertBalance(used=1, paid=8, left=7)

    def test_finished_subscription_still_shows_the_numbers(self):
        self.pay(2)
        self.done(2, 3)
        self.assertBalance(used=2, paid=2, left=0)
        self.assertTrue(self.balance().needs_attention)

    def test_lessons_over_the_paid_ones_are_shown_apart(self):
        self.pay(2)
        self.done(2, 3, 4)
        self.assertBalance(used=2, paid=2, left=0, extra=1)

    def test_early_payment_keeps_the_rest_of_the_previous_one(self):
        self.pay(4, day=1)
        self.done(2, 3)
        self.pay(4, day=10)
        self.assertBalance(used=2, paid=8, left=6)
        # Старые два тратятся первыми, потом первый абонемент закрывается.
        self.done(11, 12)
        self.assertBalance(used=0, paid=4, left=4)
        self.done(13)
        self.assertBalance(used=1, paid=4, left=3)
        self.assertEqual(len(self.balance().closed), 1)

    def test_new_payment_covers_the_debt(self):
        self.pay(2, day=1)
        self.done(2, 3, 4)
        hint = services.subscription_start_hint(self.student, now=NOW)
        self.assertEqual(hint, date(2027, 3, 4))
        services.save_subscription(self.student, 4, hint)
        self.assertBalance(used=1, paid=4, left=3)

    def test_lessons_between_two_payments_are_not_a_debt(self):
        """Между абонементами платили поштучно: новый начат позже нарочно."""
        self.pay(2, day=1)
        self.done(2, 3, 4)
        self.pay(4, day=10)
        self.assertBalance(used=0, paid=4, left=4)

    def test_payment_for_the_future_does_not_hide_the_debt(self):
        self.pay(1, day=1)
        self.done(2, 3)
        services.save_subscription(self.student, 4, date(2027, 4, 5))
        self.assertBalance(used=0, paid=4, left=4, extra=1)

    def test_payment_day(self):
        self.pay(8, next_payment_on=date(2027, 3, 31))
        self.assertFalse(self.balance(now=on(30)).is_payment_due)
        self.assertTrue(self.balance(now=on(31)).is_payment_due)

    def test_payment_date_comes_from_the_last_payment(self):
        self.pay(4, day=1, next_payment_on=date(2027, 3, 10))
        self.pay(4, day=10, next_payment_on=date(2027, 4, 10))
        self.assertEqual(self.balance().next_payment_on, date(2027, 4, 10))

    def test_hint_is_today_without_debts(self):
        self.assertEqual(
            services.subscription_start_hint(self.student, now=NOW), date(2027, 3, 31)
        )

    def test_same_start_twice_is_refused(self):
        self.pay(8)
        with self.assertRaises(ValidationError):
            self.pay(8)
        self.assertEqual(Subscription.objects.count(), 1)

    def test_next_payment_must_be_later(self):
        with self.assertRaises(ValidationError):
            self.pay(8, day=10, next_payment_on=date(2027, 3, 10))

    def test_list_takes_the_same_number_of_queries(self):
        ids = []
        for number in range(4):
            student = make_student(email=f"s{number}@test.local")
            self.pay(4, student=student)
            self.done(2, student=student)
            ids.append(student.pk)
        # Абонементы, уроки и два запроса за поясом репетитора.
        with self.assertNumQueries(4):
            services.subscription_balances(ids[:1], now=NOW)
        with self.assertNumQueries(4):
            services.subscription_balances(ids, now=NOW)


class MarkTests(SubscriptionCase):
    def test_undo_returns_the_lesson_to_the_subscription(self):
        self.pay(8)
        lesson = make_lesson(self.student, starts_at_utc=on(5))
        services.mark_lesson_done(lesson, now=on(7))
        services.undo_lesson_done(lesson)
        self.assertBalance(used=0, paid=8, left=8)
        lesson.refresh_from_db()
        self.assertEqual(lesson.status, LessonStatus.PLANNED)
        self.student.student_profile.refresh_from_db()
        self.assertEqual(self.student.student_profile.lessons_done_count, 0)

    def test_only_a_done_lesson_can_be_undone(self):
        lesson = make_lesson(self.student, status=LessonStatus.CANCELLED)
        with self.assertRaises(ValidationError):
            services.undo_lesson_done(lesson)

    def test_unmarked_are_finished_planned_lessons(self):
        old = make_lesson(self.student, starts_at_utc=on(5))
        make_lesson(self.student, starts_at_utc=NOW - timedelta(minutes=10))
        make_lesson(self.student, starts_at_utc=NOW + timedelta(days=1))
        self.done(6)
        make_lesson(
            self.student, starts_at_utc=on(7), status=LessonStatus.CANCELLED
        )
        self.assertEqual(services.unmarked_lessons(now=NOW), [old])


class PagesTests(SubscriptionCase):
    def setUp(self):
        super().setUp()
        self.today = services.tutor_local_date(timezone.now())
        self.client.force_login(self.tutor)

    def lesson_ago(self, days, **kwargs):
        return make_lesson(
            self.student,
            starts_at_utc=timezone.now() - timedelta(days=days),
            **kwargs,
        )

    def new_payment(self, **data):
        return self.client.post(
            reverse("tutor_subscription_new", args=[self.student.pk]),
            {
                "lessons": 8,
                "starts_on": (self.today - timedelta(days=10)).isoformat(),
                "next_payment_on": (self.today + timedelta(days=20)).isoformat(),
                **data,
            },
        )

    def test_tutor_adds_changes_and_deletes_a_payment(self):
        card = reverse("tutor_student", args=[self.student.pk])
        self.assertRedirects(self.new_payment(), card)
        self.lesson_ago(2, status=LessonStatus.DONE)
        self.assertContains(self.client.get(card), "1 из 8")

        subscription = Subscription.objects.get()
        address = reverse("tutor_subscription", args=[subscription.pk])
        self.assertContains(self.client.get(address), 'value="8"')
        self.client.post(
            address,
            {"lessons": 4, "starts_on": subscription.starts_on.isoformat()},
        )
        subscription.refresh_from_db()
        self.assertEqual(subscription.lessons, 4)
        self.assertIsNone(subscription.next_payment_on)

        delete = reverse("tutor_subscription_delete", args=[subscription.pk])
        self.assertEqual(self.client.get(delete).status_code, 405)
        self.assertRedirects(self.client.post(delete), card)
        self.assertFalse(Subscription.objects.exists())
        self.assertEqual(services.lessons_done(self.student), 1)

    def test_bad_numbers_and_double_click(self):
        for lessons in ("0", "-3", "1000", "много", ""):
            self.assertEqual(self.new_payment(lessons=lessons).status_code, 200)
        self.assertFalse(Subscription.objects.exists())
        self.new_payment()
        self.assertContains(self.new_payment(), "уже есть")
        self.assertEqual(Subscription.objects.count(), 1)

    def test_students_list_shows_the_rest(self):
        self.new_payment()
        page = self.client.get(reverse("tutor_students"))
        self.assertContains(page, "Осталось занятий: 8 из 8")
        self.assertContains(page, "проведено: 0")

    def test_today_asks_about_unmarked_lessons(self):
        lesson = self.lesson_ago(3)
        home = reverse("tutor_home")
        self.assertContains(self.client.get(home), "Урок состоялся?")
        answer = self.client.post(
            reverse("tutor_lesson_done", args=[lesson.pk]), {"back": "today"}
        )
        self.assertRedirects(answer, home)
        self.assertNotContains(self.client.get(home), "Урок состоялся?")

    def test_mark_is_removed_from_the_lesson_page(self):
        lesson = self.lesson_ago(3, status=LessonStatus.DONE)
        page = reverse("tutor_lesson", args=[lesson.pk])
        undo = reverse("tutor_lesson_undone", args=[lesson.pk])
        self.assertContains(self.client.get(page), undo)
        self.assertRedirects(self.client.post(undo), page)
        lesson.refresh_from_db()
        self.assertEqual(lesson.status, LessonStatus.PLANNED)

    def test_student_sees_only_own_numbers(self):
        other = make_student(email="other@test.local")
        services.save_subscription(other, 77, self.today - timedelta(days=5))
        self.new_payment()
        self.lesson_ago(2, status=LessonStatus.DONE)
        self.client.force_login(self.student)

        page = self.client.get(reverse("schedule"))
        self.assertContains(page, "1 из 8")
        self.assertContains(page, "Осталось занятий")
        self.assertContains(page, "Следующая оплата")
        self.assertNotContains(page, "77")

    def test_student_without_subscription_sees_the_total(self):
        self.lesson_ago(2, status=LessonStatus.DONE)
        self.client.force_login(self.student)
        page = self.client.get(reverse("schedule"))
        self.assertContains(page, "Всего проведено уроков: 1.")
        self.assertNotContains(page, "Абонемент")

    def test_student_cannot_touch_payments(self):
        self.new_payment()
        subscription = Subscription.objects.get()
        lesson = self.lesson_ago(2, status=LessonStatus.DONE)
        self.client.force_login(self.student)
        for name, pk in (
            ("tutor_subscription_new", self.student.pk),
            ("tutor_subscription", subscription.pk),
            ("tutor_subscription_delete", subscription.pk),
            ("tutor_lesson_undone", lesson.pk),
        ):
            answer = self.client.post(
                reverse(name, args=[pk]),
                {"lessons": 100, "starts_on": self.today.isoformat()},
            )
            self.assertEqual(answer.status_code, 404, name)
        subscription.refresh_from_db()
        self.assertEqual(subscription.lessons, 8)
        self.assertEqual(self.student.role, Role.STUDENT)

    def test_spanish_page_is_translated(self):
        self.new_payment()
        self.student.language = "es"
        self.student.save()
        self.client.force_login(self.student)
        with translation.override("es"):
            page = self.client.get(reverse("schedule"))
        self.assertContains(page, "Clases restantes")
        self.assertContains(page, "Próximo pago")
