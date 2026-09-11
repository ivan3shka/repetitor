"""Расписание в кабинете репетитора: окна, исключения и их след в слотах. §16 ТЗ."""

from datetime import time, timedelta
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import (
    AvailabilityMode,
    Duration,
    ExceptionType,
    LessonStatus,
    Mode,
)
from core.models import Availability, AvailabilityException
from core.tests.base import TestCase
from core.tests.factories import (
    make_availability,
    make_exception,
    make_lesson,
    make_series,
    make_student,
    make_tutor,
)

UTC = ZoneInfo("UTC")

# Окно на 10:00–12:00 даёт три часовых слота: 10:00, 10:30 и 11:00 — дальше
# занятие не влезает в окно целиком. Полуторачасовых в том же окне два.
SLOTS_PER_WINDOW = 3
LONG_SLOTS_PER_WINDOW = 2
# Горизонт предпросмотра — две недели, поэтому день недели попадает в него
# дважды: через 3 дня и через 10.
WINDOW_DAYS = 2


def window_fields(**kwargs):
    """POST для формы окна. Буферы обязательны: у поля есть значение по умолчанию,
    но пустым оно быть не может."""
    fields = {
        "weekday": kwargs.pop("weekday", 0),
        "time_from": kwargs.pop("time_from", "10:00"),
        "time_to": kwargs.pop("time_to", "12:00"),
        "mode": kwargs.pop("mode", AvailabilityMode.ANY),
        "location": kwargs.pop("location", ""),
        "buffer_before_minutes": kwargs.pop("buffer_before_minutes", 0),
        "buffer_after_minutes": kwargs.pop("buffer_after_minutes", 0),
    }
    fields.update(kwargs)
    return fields


def exception_fields(day, **kwargs):
    fields = {
        "date": day.isoformat(),
        "type": kwargs.pop("type", ExceptionType.CLOSED),
        "time_from": kwargs.pop("time_from", ""),
        "time_to": kwargs.pop("time_to", ""),
        "mode": kwargs.pop("mode", AvailabilityMode.ANY),
        "location": kwargs.pop("location", ""),
    }
    fields.update(kwargs)
    return fields


def preview_moments(groups):
    """Все моменты предпросмотра одним множеством: удобно сравнивать."""
    return {
        slot.starts_at.astimezone(UTC)
        for group in groups
        for day in group.days
        for slot in day.slots
    }


class AccessTests(TestCase):
    """Правка расписания — часть кабинета репетитора, правило доступа общее."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.window = make_availability()
        self.exception = make_exception(timezone.now().date() + timedelta(days=3))

    def pages(self):
        return [
            reverse("tutor_availability"),
            reverse("tutor_window_new"),
            reverse("tutor_window", args=[self.window.pk]),
            reverse("tutor_exception_new"),
            reverse("tutor_exception", args=[self.exception.pk]),
        ]

    def test_anonymous_is_sent_to_login(self):
        for url in self.pages():
            with self.subTest(page=url):
                self.assertRedirects(
                    self.client.get(url), f"{reverse('login')}?next={url}"
                )

    def test_student_gets_404(self):
        self.client.force_login(make_student())
        for url in self.pages():
            with self.subTest(page=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_student_cannot_delete(self):
        """Прятать кнопку — не защита: POST ученика тоже не проходит (§13 ТЗ)."""
        self.client.force_login(make_student())
        response = self.client.post(
            reverse("tutor_window_delete", args=[self.window.pk])
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Availability.objects.filter(pk=self.window.pk).exists())

    def test_unknown_window_is_404(self):
        self.client.force_login(self.tutor)
        self.assertEqual(
            self.client.get(reverse("tutor_window", args=[10 ** 6])).status_code, 404
        )


class ScheduleTestCase(TestCase):
    """Общая обстановка: репетитор, ученик и день, попадающий в горизонт."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student(full_name="Анна Соколова")
        self.client.force_login(self.tutor)
        # День через три дня: дальше суточной отсечки и внутри горизонта.
        self.day = timezone.now().astimezone(UTC).date() + timedelta(days=3)
        self.weekday = self.day.weekday()

    def get_page(self):
        response = self.client.get(reverse("tutor_availability"))
        self.assertEqual(response.status_code, 200)
        return response


class WeekTemplateTests(ScheduleTestCase):
    """Окна недели: показать, завести, поправить, убрать."""

    def test_all_seven_days_are_listed_even_empty(self):
        """Пустой день — тоже строка: в него добавляют окно."""
        response = self.get_page()
        self.assertEqual(len(response.context["week"]), 7)
        self.assertContains(response, "Понедельник")

    def test_window_is_created_from_the_cabinet(self):
        response = self.client.post(
            reverse("tutor_window_new"),
            window_fields(weekday=self.weekday, location="Кафе"),
        )
        self.assertRedirects(response, reverse("tutor_availability"))

        window = Availability.objects.get()
        self.assertEqual(window.weekday, self.weekday)
        self.assertEqual(window.time_from, time(10, 0))
        self.assertEqual(window.location, "Кафе")

    def test_window_is_edited(self):
        window = make_availability(
            weekday=self.weekday, time_from=time(10, 0), time_to=time(12, 0)
        )
        self.client.post(
            reverse("tutor_window", args=[window.pk]),
            window_fields(weekday=self.weekday, time_to="11:00"),
        )
        window.refresh_from_db()
        self.assertEqual(window.time_to, time(11, 0))

    def test_window_is_removed(self):
        window = make_availability(weekday=self.weekday)
        self.client.post(reverse("tutor_window_delete", args=[window.pk]))
        self.assertFalse(Availability.objects.exists())

    def test_backwards_window_is_refused(self):
        """Окно концом раньше начала не ломается, а просто не даёт слотов."""
        response = self.client.post(
            reverse("tutor_window_new"),
            window_fields(time_from="14:00", time_to="10:00"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Availability.objects.exists())
        self.assertContains(response, "раньше")

    def test_lessons_survive_a_removed_window(self):
        """Окно говорит, когда можно записаться, а урок — отдельная договорённость."""
        window = make_availability(weekday=self.weekday)
        lesson = make_lesson(
            self.student,
            starts_at_utc=timezone.now().replace(microsecond=0) + timedelta(days=3),
        )
        self.client.post(reverse("tutor_window_delete", args=[window.pk]))
        lesson.refresh_from_db()
        self.assertEqual(lesson.status, LessonStatus.PLANNED)


class ExceptionTests(ScheduleTestCase):
    """Исключения: не работаю в эту дату и дополнительное окно."""

    def test_closed_day_is_created(self):
        self.client.post(reverse("tutor_exception_new"), exception_fields(self.day))
        exception = AvailabilityException.objects.get()
        self.assertEqual(exception.date, self.day)
        self.assertEqual(exception.type, ExceptionType.CLOSED)

    def test_extra_window_needs_time(self):
        response = self.client.post(
            reverse("tutor_exception_new"),
            exception_fields(self.day, type=ExceptionType.EXTRA),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AvailabilityException.objects.exists())
        self.assertContains(response, "дополнительного окна")

    def test_exception_is_removed(self):
        exception = make_exception(self.day)
        self.client.post(reverse("tutor_exception_delete", args=[exception.pk]))
        self.assertFalse(AvailabilityException.objects.exists())

    def test_past_exceptions_are_not_listed(self):
        """Прошедшие исключения уже ни на что не влияют."""
        make_exception(timezone.now().date() - timedelta(days=1))
        upcoming = make_exception(self.day)
        self.assertEqual(
            [item.pk for item in self.get_page().context["exceptions"]], [upcoming.pk]
        )


class SlotPreviewTests(ScheduleTestCase):
    """Рядом с окнами — то, что из них получилось. §16 ТЗ."""

    def test_preview_shows_exactly_what_the_student_sees(self):
        """Предпросмотр и кабинет ученика считают слоты одной функцией (§2 ТЗ)."""
        make_availability(
            weekday=self.weekday, time_from=time(10, 0), time_to=time(12, 0)
        )
        # Пояс у репетитора и у ученика в тестах один, поэтому диапазон дат
        # у обоих расчётов одинаковый и множества сравнимы напрямую.
        now = timezone.now()
        student_slots = {
            slot.starts_at.astimezone(UTC)
            for slot in services.get_free_slots(
                self.student,
                now.date(),
                now.date() + services.AVAILABILITY_PREVIEW,
                now=now,
            )
        }
        self.assertEqual(
            preview_moments(services.free_slot_preview(now=now)), student_slots
        )

    def test_preview_is_grouped_by_how_students_study(self):
        """Полтора часа влезают не везде, куда влезает час, — считаем отдельно."""
        long_student = make_student(email="boris@test.local", full_name="Борис")
        make_series(
            long_student, weekday=self.weekday, duration_minutes=Duration.LONG
        )
        make_availability(
            weekday=self.weekday, time_from=time(10, 0), time_to=time(12, 0)
        )

        groups = {
            (group.duration_minutes, group.mode): group
            for group in services.free_slot_preview()
        }
        self.assertEqual(
            sorted(groups), [(Duration.SHORT, Mode.ONLINE), (Duration.LONG, Mode.ONLINE)]
        )
        # Часовых слотов в окне три, полуторачасовых — два: 10:00 и 10:30.
        short = groups[(Duration.SHORT, Mode.ONLINE)]
        long_group = groups[(Duration.LONG, Mode.ONLINE)]
        self.assertEqual(
            sum(len(day.slots) for day in short.days),
            SLOTS_PER_WINDOW * WINDOW_DAYS,
        )
        self.assertEqual(
            sum(len(day.slots) for day in long_group.days),
            LONG_SLOTS_PER_WINDOW * WINDOW_DAYS,
        )
        self.assertEqual(
            [student.full_name for student in short.students], ["Анна Соколова"]
        )

    def test_preview_works_without_students(self):
        """Проверить окна глазами нужно и до первого ученика."""
        self.student.delete()
        make_availability(weekday=self.weekday)
        groups = services.free_slot_preview()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].students, [])


class SlotChangeTests(ScheduleTestCase):
    """Изменил окно — видно, что у учеников появилось или пропало. §16 ТЗ."""

    def change_after(self, url, data=None):
        """Сделать правку и вернуть разницу со страницы расписания.

        Редирект нарочно не проходим: разница показывается один раз, и
        лишний заход на страницу забрал бы её себе.
        """
        response = self.client.post(url, data or {})
        self.assertRedirects(
            response, reverse("tutor_availability"), fetch_redirect_response=False
        )
        return self.get_page().context["change"]

    def test_new_window_shows_what_appeared(self):
        change = self.change_after(
            reverse("tutor_window_new"),
            window_fields(weekday=self.weekday),
        )
        self.assertEqual(change["appeared_total"], SLOTS_PER_WINDOW * WINDOW_DAYS)
        self.assertEqual(change["disappeared_total"], 0)
        # Первый появившийся слот — 10:00 того самого дня.
        self.assertEqual(change["appeared"][0].astimezone(UTC).hour, 10)

    def test_shrunk_window_shows_what_disappeared(self):
        window = make_availability(
            weekday=self.weekday, time_from=time(10, 0), time_to=time(12, 0)
        )
        change = self.change_after(
            reverse("tutor_window", args=[window.pk]),
            window_fields(weekday=self.weekday, time_to="11:00"),
        )
        # В окне до 11:00 остаётся только слот на 10:00: 10:30 и 11:00
        # целиком в него уже не влезают.
        self.assertEqual(change["disappeared_total"], 2 * WINDOW_DAYS)
        self.assertEqual(change["appeared_total"], 0)
        first = change["disappeared"][0].astimezone(UTC)
        self.assertEqual((first.hour, first.minute), (10, 30))

    def test_removed_window_shows_what_disappeared(self):
        window = make_availability(
            weekday=self.weekday, time_from=time(10, 0), time_to=time(12, 0)
        )
        change = self.change_after(reverse("tutor_window_delete", args=[window.pk]))
        self.assertEqual(change["disappeared_total"], SLOTS_PER_WINDOW * WINDOW_DAYS)

    def test_closed_day_shows_what_disappeared(self):
        make_availability(
            weekday=self.weekday, time_from=time(10, 0), time_to=time(12, 0)
        )
        change = self.change_after(
            reverse("tutor_exception_new"), exception_fields(self.day)
        )
        # Закрыт один день из двух, попавших в горизонт.
        self.assertEqual(change["disappeared_total"], SLOTS_PER_WINDOW)

    def test_extra_window_shows_what_appeared(self):
        change = self.change_after(
            reverse("tutor_exception_new"),
            exception_fields(
                self.day,
                type=ExceptionType.EXTRA,
                time_from="15:00",
                time_to="17:00",
            ),
        )
        self.assertEqual(change["appeared_total"], SLOTS_PER_WINDOW)
        self.assertEqual(change["appeared"][0].astimezone(UTC).hour, 15)

    def test_change_is_shown_once(self):
        """Разница живёт до первой отрисовки: обновил страницу — её нет."""
        self.client.post(
            reverse("tutor_window_new"), window_fields(weekday=self.weekday)
        )
        self.assertIsNotNone(self.get_page().context["change"])
        self.assertIsNone(self.get_page().context["change"])

    def test_long_list_is_cut_and_counted(self):
        """Снять окно на весь день — это десятки слотов, перечислять их незачем."""
        make_availability(
            weekday=self.weekday, time_from=time(8, 0), time_to=time(20, 0)
        )
        change = self.change_after(
            reverse("tutor_exception_new"), exception_fields(self.day)
        )
        self.assertEqual(change["disappeared_total"], 23)
        self.assertEqual(len(change["disappeared"]), change["shown"])
