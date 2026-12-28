"""Демо-данные для разработки: репетитор, три ученика, месяц расписания.

Команда идемпотентна — запускай сколько угодно раз, дублей не появится.
"""

import json
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.choices import (
    AuthorRole,
    AvailabilityMode,
    ContactType,
    Duration,
    Language,
    LessonStatus,
    Mode,
    PreferredMode,
    Role,
    SchoolSystem,
    Weekday,
)
from core.management.commands.landing_content import load_landing
from core.models import (
    Availability,
    Homework,
    Lead,
    Lesson,
    LessonSeries,
    Message,
    Review,
    SiteSettings,
    StudentProfile,
    Subscription,
    Thread,
    User,
)

DEMO_DOMAIN = "@example.com"
DEMO_PASSWORD = "demo12345"
LANDING_CONTENT = Path(settings.BASE_DIR) / "core/fixtures/landing_demo.json"

TUTOR = {
    "email": f"tutor{DEMO_DOMAIN}",
    "full_name": "Алексей Демидов",
    "timezone": "America/Argentina/Buenos_Aires",
    "language": Language.RU,
}

STUDENTS = [
    {
        "email": f"anna{DEMO_DOMAIN}",
        "full_name": "Анна Соколова",
        "language": Language.RU,
        "timezone": "Europe/Moscow",
        "profile": {
            "grade": "9 класс",
            "school_system": SchoolSystem.RU,
            "goal": "ОГЭ по математике на «5»",
            "default_mode": Mode.ONLINE,
            "meet_link": "https://meet.example.com/anna",
        },
        "series": {"weekday": Weekday.TUESDAY, "time": time(17, 0), "duration": Duration.SHORT},
    },
    {
        "email": f"diana{DEMO_DOMAIN}",
        "full_name": "Диана Орлова",
        "language": Language.RU,
        "timezone": "America/New_York",
        "profile": {
            "grade": "8th grade",
            "school_system": SchoolSystem.US,
            "goal": "Algebra 1, текстовые задачи на английском",
            "default_mode": Mode.ONLINE,
            "meet_link": "https://meet.example.com/diana",
        },
        "series": {"weekday": Weekday.THURSDAY, "time": time(16, 30), "duration": Duration.LONG},
    },
    {
        "email": f"maria{DEMO_DOMAIN}",
        "full_name": "María Gómez",
        "language": Language.ES,
        "timezone": "America/Argentina/Buenos_Aires",
        "profile": {
            "grade": "3er año",
            "school_system": SchoolSystem.AR,
            "goal": "Подтянуть школьную программу",
            "default_mode": Mode.OFFLINE,
            "offline_note": "Дома у ученика",
        },
        "series": {"weekday": Weekday.SATURDAY, "time": time(12, 0), "duration": Duration.SHORT},
    },
]

WEEKS_AHEAD = 4


class Command(BaseCommand):
    help = "Создаёт демо-данные для разработки"

    def add_arguments(self, parser):
        parser.add_argument(
            "--flush",
            action="store_true",
            help="Сначала удалить прежние демо-данные",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        # Команда создаёт администратора с паролем, который лежит в git.
        if not settings.DEBUG:
            raise CommandError("seed_demo — только для разработки, нужен DEBUG=1")
        self.verbosity = options["verbosity"]
        if options["flush"]:
            self._flush()

        tutor = self._create_tutor()
        self._create_availability()
        students = [self._create_student(data) for data in STUDENTS]
        lessons = self._create_lessons(students)
        self._create_subscription(students[0])
        self._create_homework(lessons)
        self._create_thread_messages(tutor, students)
        self._create_reviews(students)
        self._create_site_content()
        self._create_leads()

        if options["verbosity"]:
            self.stdout.write(self.style.SUCCESS("Демо-данные готовы."))
            self.stdout.write(
                f"Вход: {TUTOR['email']} / {DEMO_PASSWORD} (и так же ученики)"
            )

    # --- шаги ----------------------------------------------------------------

    def _flush(self):
        deleted, _ = User.objects.filter(email__endswith=DEMO_DOMAIN).delete()
        Availability.objects.all().delete()
        Lead.objects.filter(name__startswith="Демо").delete()
        if self.verbosity:
            self.stdout.write(f"Удалено объектов: {deleted}")

    def _create_tutor(self):
        tutor, created = User.objects.get_or_create(
            email=TUTOR["email"],
            defaults={
                "full_name": TUTOR["full_name"],
                "role": Role.TUTOR,
                "language": TUTOR["language"],
                "timezone": TUTOR["timezone"],
                "is_staff": True,
                "is_superuser": True,
            },
        )
        if created:
            tutor.set_password(DEMO_PASSWORD)
            tutor.save()
        return tutor

    def _create_availability(self):
        windows = [
            (Weekday.TUESDAY, time(9, 0), time(21, 0), AvailabilityMode.ANY),
            (Weekday.THURSDAY, time(9, 0), time(21, 0), AvailabilityMode.ANY),
            (Weekday.SATURDAY, time(10, 0), time(16, 0), AvailabilityMode.ONLINE),
        ]
        for weekday, time_from, time_to, mode in windows:
            Availability.objects.get_or_create(
                weekday=weekday,
                time_from=time_from,
                defaults={
                    "time_to": time_to,
                    "mode": mode,
                    "buffer_before_minutes": 15,
                    "buffer_after_minutes": 15,
                },
            )

    def _create_student(self, data):
        student, created = User.objects.get_or_create(
            email=data["email"],
            defaults={
                "full_name": data["full_name"],
                "role": Role.STUDENT,
                "language": data["language"],
                "timezone": data["timezone"],
                "must_change_password": True,
            },
        )
        if created:
            student.set_password(DEMO_PASSWORD)
            student.save()

        # update_or_create, а не get_or_create: пустой профиль ученику уже
        # завёл сигнал на post_save, и defaults до него бы не доехали.
        StudentProfile.objects.update_or_create(
            user=student, defaults=data["profile"]
        )
        Thread.objects.get_or_create(student=student)

        series_data = data["series"]
        LessonSeries.objects.get_or_create(
            student=student,
            weekday=series_data["weekday"],
            time_local=series_data["time"],
            defaults={
                "duration_minutes": series_data["duration"],
                "mode": data["profile"]["default_mode"],
                "active_from": timezone.now().date() - timedelta(days=30),
            },
        )
        return student

    def _create_lessons(self, students):
        """Уроки на месяц назад и на месяц вперёд — как это делала бы ночная задача."""
        created = []
        today = timezone.now().date()
        for student in students:
            series = student.lesson_series.first()
            tz = ZoneInfo(student.timezone)
            for offset in range(-WEEKS_AHEAD * 7, WEEKS_AHEAD * 7):
                day = today + timedelta(days=offset)
                if day.weekday() != series.weekday:
                    continue
                # Время серии задано в поясе ученика, в базу кладём UTC.
                local_start = datetime.combine(day, series.time_local, tzinfo=tz)
                lesson, is_new = Lesson.objects.get_or_create(
                    series=series,
                    series_date=day,
                    defaults={
                        "student": student,
                        "starts_at_utc": local_start.astimezone(ZoneInfo("UTC")),
                        "duration_minutes": series.duration_minutes,
                        "mode": series.mode,
                        "status": (
                            LessonStatus.DONE if day < today else LessonStatus.PLANNED
                        ),
                    },
                )
                if is_new:
                    created.append(lesson)

            done_count = student.lessons.filter(status=LessonStatus.DONE).count()
            StudentProfile.objects.filter(user=student).update(
                lessons_done_count=done_count
            )
        return created

    def _create_subscription(self, student):
        """Абонемент одному ученику: у остальных видно, как выглядит без него."""
        today = timezone.now().date()
        if not student.subscriptions.exists():
            Subscription.objects.create(
                student=student,
                lessons=8,
                starts_on=today - timedelta(days=WEEKS_AHEAD * 7),
                next_payment_on=today + timedelta(days=WEEKS_AHEAD * 7),
            )

    def _create_homework(self, lessons):
        """Пара домашек к ближайшим будущим урокам."""
        now = timezone.now()
        upcoming = [
            lesson
            for lesson in sorted(lessons, key=lambda item: item.starts_at_utc)
            if lesson.starts_at_utc > now
        ][:2]
        texts = [
            "Параграф 12, задачи 4–9. Задачу 9 разбери письменно, с пояснениями.",
            "Worksheet 3: задачи 1–8. Условия переведи и запиши уравнениями.",
        ]
        for lesson, text in zip(upcoming, texts):
            Homework.objects.get_or_create(
                lesson=lesson,
                defaults={
                    "text": text,
                    "due_at_utc": lesson.starts_at_utc - timedelta(hours=12),
                },
            )

    def _create_thread_messages(self, tutor, students):
        """Немного переписки, чтобы лента не была пустой."""
        student = students[0]
        thread = student.thread
        if thread.messages.exists():
            return

        homework = Homework.objects.filter(lesson__student=student).first()
        Message.objects.create(
            thread=thread,
            author=student,
            text="Здравствуйте! Не понимаю задачу 9, можно подсказку?",
            homework=homework,
        )
        answer = Message.objects.create(
            thread=thread,
            author=tutor,
            text="Привет! Начни с замены t = x², дальше обычное квадратное.",
            homework=homework,
        )
        thread.last_message_at = answer.created_at
        thread.unread_for_student = 1
        thread.save()

    def _create_reviews(self, students):
        payloads = [
            {
                "student": students[0],
                "author_role": AuthorRole.PARENT,
                "rating": 5,
                "text": "Дочь наконец перестала бояться математики. Спасибо!",
                "language": Language.RU,
                "is_published": True,
                "display_signature": "Мама Ани, 9 класс",
            },
            {
                "student": students[2],
                "author_role": AuthorRole.STUDENT,
                "rating": 5,
                "text": "Explica con mucha paciencia. Aprobé el parcial sin problemas.",
                "language": Language.ES,
                "is_published": False,
            },
        ]
        for payload in payloads:
            Review.objects.get_or_create(
                student=payload["student"],
                text=payload["text"],
                defaults=payload,
            )

    def _create_site_content(self):
        """Тексты лендинга — тем же файлом, каким их переносят на сервер."""
        if SiteSettings.load().hero_title_ru:
            return
        with LANDING_CONTENT.open(encoding="utf-8") as file:
            load_landing(json.load(file))

    def _create_leads(self):
        Lead.objects.get_or_create(
            name="Демо Родитель",
            defaults={
                "contact": "@demo_parent",
                "contact_type": ContactType.TELEGRAM,
                "goal": "Подтянуть геометрию до конца четверти",
                "preferred_mode": PreferredMode.ONLINE,
                "language": Language.RU,
                "consent": True,
            },
        )
