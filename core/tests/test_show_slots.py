"""Смоук на смотровую команду show_slots: она читает и печатает, не более."""

from datetime import time
from io import StringIO

from django.core.management import call_command

from core.choices import AvailabilityMode, Weekday
from core.models import Lesson
from core.tests.base import TestCase
from core.tests.factories import make_availability, make_student, make_tutor

MOSCOW = "Europe/Moscow"
BUENOS_AIRES = "America/Argentina/Buenos_Aires"


class ShowSlotsTests(TestCase):
    def run_command(self, *args, **kwargs):
        out, err = StringIO(), StringIO()
        call_command("show_slots", *args, stdout=out, stderr=err, **kwargs)
        return out.getvalue(), err.getvalue()

    def test_prints_windows_and_slots_in_both_timezones(self):
        make_tutor(timezone=BUENOS_AIRES, full_name="Алексей Демидов")
        make_student(email="anna@test.local", full_name="Анна Соколова", timezone=MOSCOW)
        make_availability(
            weekday=Weekday.TUESDAY,
            time_from=time(9, 0),
            time_to=time(21, 0),
            mode=AvailabilityMode.ANY,
        )

        out, _err = self.run_command("anna@test.local")

        self.assertIn("Алексей Демидов", out)
        self.assertIn(BUENOS_AIRES, out)
        self.assertIn("Анна Соколова", out)
        # Москва впереди Буэнос-Айреса на шесть часов круглый год.
        self.assertIn("на 6 ч впереди меня", out)
        self.assertIn("у меня", out)

    def test_says_so_when_there_is_nothing_to_show(self):
        make_tutor(timezone=BUENOS_AIRES)
        make_student(email="anna@test.local")

        out, _err = self.run_command()

        self.assertIn("Окна доступности не заданы", out)
        self.assertIn("Свободных слотов нет", out)

    def test_unknown_student_is_reported(self):
        make_tutor(timezone=BUENOS_AIRES)

        _out, err = self.run_command("нет-такого@test.local")

        self.assertIn("не найден", err)

    def test_without_a_tutor_it_refuses_to_guess(self):
        """Без репетитора непонятно, в каком поясе заданы окна."""
        make_student(email="anna@test.local")

        out, err = self.run_command()

        self.assertIn("нет пользователя с ролью", err)
        self.assertEqual(out, "")

    def test_command_changes_nothing(self):
        make_tutor(timezone=BUENOS_AIRES)
        make_student(email="anna@test.local", timezone=MOSCOW)
        make_availability(weekday=Weekday.TUESDAY)

        self.run_command()

        self.assertEqual(Lesson.objects.count(), 0)
