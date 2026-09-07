"""Показать свободные слоты глазами — для проверки, а не для работы.

Команда ничего не меняет, только читает. Нужна затем, чтобы своими глазами
увидеть главное место, где легко ошибиться: как одно и то же окно доступности
выглядит у учеников в разных часовых поясах (§15 ТЗ).

Рядом с местным временем ученика каждая строка показывает то же самое время
в поясе репетитора — если пояса считаются неверно, это видно сразу.

    python manage.py show_slots
    python manage.py show_slots anna@example.com diego@example.com --weeks 2
"""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone as django_timezone, translation
from django.utils.formats import date_format

from core import services
from core.choices import ExceptionType, Role
from core.models import Availability, AvailabilityException, User

# Ширина колонки с временем ученика, чтобы столбцы не разъезжались.
TIME_COLUMN = 15


class Command(BaseCommand):
    help = (
        "Печатает окна доступности репетитора в его поясе и свободные слоты "
        "каждого ученика в поясе этого ученика. Ничего не меняет."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "emails",
            nargs="*",
            help="Кого показывать. Без аргументов — всех неархивных учеников.",
        )
        parser.add_argument(
            "--weeks",
            type=int,
            default=2,
            help="На сколько недель вперёд смотреть. По умолчанию 2.",
        )

    def handle(self, *args, **options):
        weeks = options["weeks"]
        if weeks < 1:
            self.stderr.write("--weeks должно быть не меньше 1")
            return

        # Названия дней и месяцев берём из локали, а команда идёт вне запроса,
        # где язык никто не выставил.
        translation.activate(settings.LANGUAGE_CODE)

        tutor = services.get_tutor()
        if tutor is None:
            self.stderr.write(
                "В базе нет пользователя с ролью «репетитор» — "
                "непонятно, в каком поясе заданы окна доступности."
            )
            return

        now = django_timezone.now()
        self._print_availability(tutor, now, weeks)

        students = self._students(options["emails"])
        if not students:
            self.stdout.write("\nУчеников не нашлось.")
            return

        for student in students:
            self._print_student(student, tutor, now, weeks)

    # --- части вывода --------------------------------------------------------

    def _print_availability(self, tutor, now, weeks):
        """Шаблон недели и исключения — в поясе репетитора."""
        self._header(f"МОИ ОКНА · {tutor.full_name}")
        self.stdout.write(f"Пояс: {tutor.timezone} ({self._offset(tutor, now)})\n")

        windows = Availability.objects.all()
        if not windows:
            self.stdout.write("  Окна доступности не заданы — слотов не будет ни у кого.")
        for window in windows:
            self.stdout.write(
                "  {day:<12} {time_from:%H:%M} – {time_to:%H:%M}   "
                "{mode:<8} буфер {before}/{after} мин{location}".format(
                    day=window.get_weekday_display().lower(),
                    time_from=window.time_from,
                    time_to=window.time_to,
                    mode=window.get_mode_display().lower(),
                    before=window.buffer_before_minutes,
                    after=window.buffer_after_minutes,
                    location=f"   {window.location}" if window.location else "",
                )
            )

        today = now.astimezone(ZoneInfo(tutor.timezone)).date()
        exceptions = AvailabilityException.objects.filter(
            date__gte=today, date__lte=today + timedelta(weeks=weeks)
        )
        self.stdout.write("")
        if not exceptions:
            self.stdout.write("  Исключений на этот период нет.")
        for exception in exceptions:
            extra = ""
            if exception.type == ExceptionType.EXTRA and exception.time_from:
                extra = (
                    f" {exception.time_from:%H:%M} – {exception.time_to:%H:%M}"
                    f" ({exception.get_mode_display().lower()})"
                )
            self.stdout.write(
                f"  {exception.date:%d.%m.%Y}  "
                f"{exception.get_type_display().lower()}{extra}"
            )

    def _print_student(self, student, tutor, now, weeks):
        """Свободные слоты одного ученика — в его поясе."""
        student_tz = ZoneInfo(student.timezone)
        tutor_tz = ZoneInfo(tutor.timezone)
        date_from = now.astimezone(student_tz).date()
        date_to = date_from + timedelta(weeks=weeks)

        duration = services.default_lesson_duration(student)
        mode = services.default_lesson_mode(student)

        self._header(f"{student.full_name}")
        self.stdout.write(
            f"Пояс: {student.timezone} ({self._offset(student, now)}), "
            f"{self._difference(student, tutor, now)}"
        )
        self.stdout.write(
            f"Обычно: {self._mode_name(mode)}, {duration} мин\n"
            f"Слоты с {date_from:%d.%m.%Y} по {date_to:%d.%m.%Y}, "
            f"время в поясе ученика.\n"
        )

        slots = services.get_free_slots(student, date_from, date_to, now=now)
        if not slots:
            self.stdout.write("  Свободных слотов нет: всё занято или закрыто.")
            return

        current_day = None
        for slot in slots:
            if slot.starts_at.date() != current_day:
                current_day = slot.starts_at.date()
                self.stdout.write(f"\n  {date_format(current_day, 'l, j E')}")
            ends_at = slot.starts_at + timedelta(minutes=slot.duration_minutes)
            mine = slot.starts_at.astimezone(tutor_tz)
            local = f"{slot.starts_at:%H:%M} – {ends_at:%H:%M}"
            self.stdout.write(
                f"    {local:<{TIME_COLUMN}}у меня {mine:%H:%M}   "
                f"{self._mode_name(slot.mode)}"
                f"{'   ' + slot.location if slot.location else ''}"
            )

        self.stdout.write(f"\n  Всего слотов: {len(slots)}")

    # --- мелочи --------------------------------------------------------------

    def _students(self, emails):
        students = User.objects.filter(role=Role.STUDENT, is_archived=False)
        if emails:
            students = students.filter(email__in=emails)
            missing = set(emails) - set(students.values_list("email", flat=True))
            for email in sorted(missing):
                self.stderr.write(f"Ученик {email} не найден")
        return list(students)

    def _offset(self, user, now):
        """Смещение пояса от UTC на текущий момент, например «UTC+03:00»."""
        offset = now.astimezone(ZoneInfo(user.timezone)).utcoffset()
        hours, remainder = divmod(abs(offset).total_seconds(), 3600)
        sign = "+" if offset >= timedelta() else "−"
        return f"UTC{sign}{int(hours):02d}:{int(remainder // 60):02d}"

    def _difference(self, student, tutor, now):
        """На сколько часов ученик опережает репетитора."""
        student_offset = now.astimezone(ZoneInfo(student.timezone)).utcoffset()
        tutor_offset = now.astimezone(ZoneInfo(tutor.timezone)).utcoffset()
        hours = (student_offset - tutor_offset).total_seconds() / 3600
        if not hours:
            return "тот же пояс, что и у меня"
        direction = "впереди" if hours > 0 else "позади"
        return f"на {abs(hours):g} ч {direction} меня"

    def _mode_name(self, mode):
        return {"online": "онлайн", "offline": "очно"}.get(mode, mode)

    def _header(self, title):
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(f"── {title} " + "─" * 40))
