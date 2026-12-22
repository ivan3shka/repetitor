"""Демо-данные для разработки: репетитор, три ученика, месяц расписания.

Команда идемпотентна — запускай сколько угодно раз, дублей не появится.
"""

from datetime import datetime, time, timedelta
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
from core.models import (
    Availability,
    CredentialItem,
    Direction,
    FaqItem,
    Homework,
    Lead,
    Lesson,
    LessonSeries,
    Message,
    Review,
    SiteSettings,
    StudentProfile,
    Thread,
    User,
)

DEMO_DOMAIN = "@example.com"
DEMO_PASSWORD = "demo12345"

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
            "grade": "11 класс",
            "school_system": SchoolSystem.RU,
            "goal": "ЕГЭ по профильной математике",
            "default_mode": Mode.ONLINE,
            "meet_link": "https://meet.example.com/anna",
        },
        "series": {"weekday": Weekday.TUESDAY, "time": time(17, 0), "duration": Duration.SHORT},
    },
    {
        "email": f"diego{DEMO_DOMAIN}",
        "full_name": "Diego Fernández",
        "language": Language.ES,
        "timezone": "America/Argentina/Buenos_Aires",
        "profile": {
            "grade": "5to año",
            "school_system": SchoolSystem.AR,
            "goal": "Ingreso al CBC de la UBA",
            "default_mode": Mode.OFFLINE,
            "offline_note": "Palermo, дома у ученика",
        },
        "series": {"weekday": Weekday.THURSDAY, "time": time(10, 30), "duration": Duration.LONG},
    },
    {
        "email": f"maria{DEMO_DOMAIN}",
        "full_name": "María Gómez",
        "language": Language.ES,
        "timezone": "America/Argentina/Buenos_Aires",
        "profile": {
            "grade": "3er año",
            "school_system": SchoolSystem.OTHER,
            "goal": "Подтянуть школьную программу, олимпиада OMA",
            "default_mode": Mode.ONLINE,
            "meet_link": "https://meet.example.com/maria",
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
            "Repasar límites: ejercicios 1 a 15 de la guía 3.",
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
                "display_signature": "Мама Ани, 11 класс",
            },
            {
                "student": students[1],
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
        settings_obj = SiteSettings.load()
        if not settings_obj.hero_title_ru:
            settings_obj.owner_name = TUTOR["full_name"]
            settings_obj.hero_title_ru = "Математика без зубрёжки"
            settings_obj.hero_title_es = "Matemática sin memorizar"
            settings_obj.hero_subtitle_ru = (
                "Первое занятие бесплатное: разбираем, где именно пробел, "
                "и составляем план."
            )
            settings_obj.hero_subtitle_es = (
                "Primera clase gratis: encontramos el hueco real y armamos un plan."
            )
            settings_obj.hero_cta_text_ru = "Записаться на первое занятие"
            settings_obj.hero_cta_text_es = "Reservar la primera clase"
            settings_obj.about_title_ru = "Обо мне"
            settings_obj.about_title_es = "Sobre mí"
            settings_obj.about_text_ru = (
                "Преподаю математику школьникам в России и Аргентине.\n"
                "Начинаю с диагностики: почти всегда проблема не в теме, "
                "на которой человек застрял, а в пробеле парой лет раньше."
            )
            settings_obj.about_text_es = (
                "Enseño matemática a chicos en Rusia y en Argentina.\n"
                "Empiezo con un diagnóstico: casi siempre el problema no está "
                "en el tema actual, sino en un hueco de un par de años antes."
            )
            settings_obj.price_hour_usd = 25
            settings_obj.price_note_ru = (
                "За 60 минут очно. Онлайн и длительность обсуждаем лично."
            )
            settings_obj.price_note_es = (
                "Por 60 minutos presencial. Online y duración los charlamos."
            )
            settings_obj.telegram_username = "demo_tutor"
            settings_obj.whatsapp_number = "+5491100000000"
            settings_obj.save()

        credentials = [
            ("ИТБА, прикладная математика", "2018–2023"),
            ("UBA, преподавание математики", "2023–настоящее время"),
            ("Физико-математический лицей", "2014–2018"),
            ("Международная школа", "2022–2024"),
        ]
        for order, (text, period) in enumerate(credentials):
            CredentialItem.objects.get_or_create(
                text_ru=text, defaults={"period": period, "order": order}
            )

        directions = [
            ("Школьная программа РФ", "Programa escolar ruso"),
            ("Школьная программа Аргентины", "Programa escolar argentino"),
            ("Подготовка к экзаменам", "Preparación para exámenes"),
            ("Поступление в вузы Аргентины", "Ingreso a universidades argentinas"),
            ("Олимпиады", "Olimpiadas"),
        ]
        for order, (title_ru, title_es) in enumerate(directions):
            Direction.objects.get_or_create(
                title_ru=title_ru, defaults={"title_es": title_es, "order": order}
            )

        faqs = [
            (
                "Как проходит первое занятие?",
                "Час на диагностику: смотрим, что уже получается, и где пробел.",
            ),
            (
                "Можно заниматься онлайн?",
                "Да, онлайн и очно. Формат обсуждаем на первом занятии.",
            ),
        ]
        for order, (question, answer) in enumerate(faqs):
            FaqItem.objects.get_or_create(
                question_ru=question, defaults={"answer_ru": answer, "order": order}
            )

    def _create_leads(self):
        Lead.objects.get_or_create(
            name="Демо Родитель",
            defaults={
                "contact": "@demo_parent",
                "contact_type": ContactType.TELEGRAM,
                "grade": "9 класс",
                "goal": "Подтянуть геометрию до конца четверти",
                "preferred_mode": PreferredMode.ONLINE,
                "language": Language.RU,
                "consent": True,
            },
        )
