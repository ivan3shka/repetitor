from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage
from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import (
    AvailabilityMode,
    Duration,
    ExceptionType,
    LessonStatus,
    Mode,
    RequestStatus,
    Weekday,
)
from core.models import (
    Availability,
    AvailabilityException,
    Direction,
    FaqItem,
    Lead,
    Lesson,
    LessonSeries,
    SiteSettings,
)
from core.tests.base import TestCase
from core.tests.factories import (
    make_hold,
    make_lesson,
    make_series,
    make_student,
    make_tutor,
)

UTC = ZoneInfo("UTC")


class AdminPagesTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.client.force_login(self.tutor)

    def test_content_pages_open(self):
        pages = [
            "admin:index",
            "admin:core_sitesettings_changelist",
            "admin:core_credentialitem_changelist",
            "admin:core_direction_changelist",
            "admin:core_faqitem_changelist",
            "admin:core_galleryphoto_changelist",
            "admin:core_lead_changelist",
        ]
        for name in pages:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_sortable_lists_get_drag_handles(self):
        Direction.objects.create(title_ru="Олимпиады", order=0)
        response = self.client.get(reverse("admin:core_direction_changelist"))
        # Библиотека подмешивает свой класс и скрипт — по ним и проверяем.
        self.assertContains(response, "sortable")

    def test_reordering_survives(self):
        """Порядок в базе — это то, в каком виде секция уходит на лендинг."""
        first = FaqItem.objects.create(question_ru="Первый", answer_ru="…", order=0)
        second = FaqItem.objects.create(question_ru="Второй", answer_ru="…", order=1)

        first.order, second.order = 1, 0
        first.save()
        second.save()

        self.assertEqual(
            [item.question_ru for item in FaqItem.objects.all()], ["Второй", "Первый"]
        )

    def test_site_settings_cannot_be_added_twice(self):
        SiteSettings.load()
        response = self.client.get(reverse("admin:core_sitesettings_add"))
        # Кнопки «Добавить» нет — Django отвечает отказом в правах.
        self.assertEqual(response.status_code, 403)

    def test_leads_are_read_only_and_cannot_be_created_by_hand(self):
        response = self.client.get(reverse("admin:core_lead_add"))
        self.assertEqual(response.status_code, 403)

    def test_lead_can_be_marked_processed(self):
        lead = Lead.objects.create(name="Мария", contact="@maria", consent=True)
        self.client.post(
            reverse("admin:core_lead_changelist"),
            {"action": "mark_processed", "_selected_action": [str(lead.pk)]},
        )
        lead.refresh_from_db()
        self.assertTrue(lead.is_processed)


class StaffWithoutPermissionsTests(TestCase):
    """is_staff — это пропуск в админку, а не право делать в ней что угодно.

    Свои страницы («ответить в ленту», «решить перенос») висят на
    admin_site.admin_view(), а он проверяет только is_staff и is_active.
    Пока страницы не спрашивали право на модель, сотрудник без единого права
    читал чужую переписку и отвечал в неё от имени репетитора, хотя соседний
    штатный список тредов отвечал ему 403.
    """

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor()
        self.student = make_student()
        self.thread = services.get_thread(self.student)
        services.post_message(
            student=self.student, author=self.student, text="это личное"
        )
        lesson = make_lesson(self.student)
        self.request = make_hold(lesson, lesson.starts_at_utc + timedelta(days=1))

        # Сотрудник: в админку пускают, прав не выдали ни одного.
        self.spy = make_student(email="spy@test.local", is_staff=True)
        self.client.force_login(self.spy)

    def _reply_url(self):
        return reverse("admin:core_thread_reply", args=[self.thread.pk])

    def _resolve_url(self):
        return reverse("admin:core_reschedulerequest_resolve", args=[self.request.pk])

    def test_standard_changelist_is_closed(self):
        """Опора теста: штатные страницы права проверяют, и это видно."""
        response = self.client.get(reverse("admin:core_thread_changelist"))
        self.assertEqual(response.status_code, 403)

    def test_thread_reply_does_not_show_someone_elses_feed(self):
        response = self.client.get(self._reply_url())
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, "это личное", status_code=403)

    def test_thread_reply_does_not_accept_a_message(self):
        self.client.post(self._reply_url(), {"text": "я не репетитор"})
        self.assertEqual(
            self.thread.messages.count(), 1, "в ленте осталось только своё сообщение"
        )

    def test_thread_reply_does_not_mark_the_feed_as_read(self):
        """Даже открытие страницы меняет ленту: чужие сообщения помечаются
        прочитанными. Значит, права нужны и на GET, а не только на POST."""
        message = self.thread.messages.get()
        self.assertIsNone(message.read_at)
        self.client.get(self._reply_url())
        message.refresh_from_db()
        self.assertIsNone(message.read_at, "ленту не открывали — читать нечего")

    def test_reschedule_resolve_is_closed(self):
        self.assertEqual(self.client.get(self._resolve_url()).status_code, 403)

    def test_reschedule_decision_does_not_reach_the_view(self):
        """403, а не 302: без права POST отбивается до всякой обработки."""
        response = self.client.post(self._resolve_url(), {"approve": "1", "comment": ""})
        self.assertEqual(response.status_code, 403)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, RequestStatus.PENDING)

    def test_the_tutor_still_gets_in(self):
        """Проверка не должна закрыть страницы тому, для кого они написаны."""
        self.tutor.is_staff = True
        self.tutor.is_superuser = True
        self.tutor.save()
        self.client.force_login(self.tutor)
        self.assertEqual(self.client.get(self._reply_url()).status_code, 200)
        self.assertEqual(self.client.get(self._resolve_url()).status_code, 200)


class AvailabilityAdminTests(TestCase):
    """Окна доступности и исключения заводятся в админке. §8 ТЗ.

    Раздела не было вовсе: окна существовали только в моделях и в demo-данных.
    На живом сервере это значило, что свободных слотов нет ни у кого и перенос
    урока упирается в пустой список — то есть переносы просто не работали.
    """

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True, timezone="UTC")
        self.client.force_login(self.tutor)

    def window_fields(self, weekday, time_from="10:00", time_to="12:00"):
        return {
            "weekday": weekday,
            "time_from": time_from,
            "time_to": time_to,
            "mode": AvailabilityMode.ANY,
            "location": "",
            "buffer_before_minutes": 0,
            "buffer_after_minutes": 0,
        }

    def exception_fields(self, day, kind, time_from="", time_to=""):
        return {
            "date": day.isoformat(),
            "type": kind,
            "time_from": time_from,
            "time_to": time_to,
            "mode": AvailabilityMode.ANY,
            "location": "",
        }

    def test_pages_open(self):
        pages = [
            "admin:core_availability_changelist",
            "admin:core_availability_add",
            "admin:core_availabilityexception_changelist",
            "admin:core_availabilityexception_add",
        ]
        for name in pages:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_window_from_the_admin_makes_slots_appear(self):
        """Ради этого раздел и нужен: без окна переносить некуда, с окном — есть."""
        student = make_student(timezone="UTC")
        target = (timezone.now() + timedelta(days=7)).astimezone(UTC)
        lesson = make_lesson(
            student,
            starts_at_utc=target.replace(hour=15, minute=0, second=0, microsecond=0),
        )
        self.assertEqual(services.reschedule_options(lesson), [])

        self.client.post(
            reverse("admin:core_availability_add"),
            self.window_fields(target.weekday()),
        )

        self.assertEqual(Availability.objects.count(), 1)
        self.assertTrue(services.reschedule_options(lesson))

    def test_a_window_that_ends_before_it_starts_is_refused(self):
        """Такое окно не ломается — оно просто не даёт ни одного слота."""
        response = self.client.post(
            reverse("admin:core_availability_add"),
            self.window_fields(0, time_from="18:00", time_to="10:00"),
        )

        self.assertEqual(Availability.objects.count(), 0)
        self.assertContains(response, "раньше")

    def test_closed_day_needs_no_time(self):
        day = (timezone.now() + timedelta(days=3)).date()

        self.client.post(
            reverse("admin:core_availabilityexception_add"),
            self.exception_fields(day, ExceptionType.CLOSED),
        )

        self.assertEqual(AvailabilityException.objects.count(), 1)

    def test_extra_window_without_time_is_refused(self):
        """Без времени такое исключение не появилось бы в расписании нигде."""
        day = (timezone.now() + timedelta(days=3)).date()

        response = self.client.post(
            reverse("admin:core_availabilityexception_add"),
            self.exception_fields(day, ExceptionType.EXTRA),
        )

        self.assertEqual(AvailabilityException.objects.count(), 0)
        self.assertContains(response, "укажите")

    def test_closed_day_from_the_admin_hides_the_slots(self):
        student = make_student(timezone="UTC")
        target = (timezone.now() + timedelta(days=7)).astimezone(UTC)
        lesson = make_lesson(
            student,
            starts_at_utc=target.replace(hour=15, minute=0, second=0, microsecond=0),
        )
        self.client.post(
            reverse("admin:core_availability_add"),
            self.window_fields(target.weekday()),
        )
        before = len(services.reschedule_options(lesson))
        self.assertTrue(before)

        self.client.post(
            reverse("admin:core_availabilityexception_add"),
            self.exception_fields(target.date(), ExceptionType.CLOSED),
        )

        self.assertLess(len(services.reschedule_options(lesson)), before)


class LessonSeriesAdminTests(TestCase):
    """Регулярное занятие заводится в админке. §5 и §8 ТЗ.

    Раздела не было вовсе: LessonSeries не была зарегистрирована. Уроки
    строит extend_schedule по сериям, и пока серию завести негде, у живого
    ученика расписание остаётся пустым — ночная задача строит их не из чего.
    """

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.client.force_login(self.tutor)
        self.student = make_student(timezone="UTC")

    def series_fields(self, **overrides):
        day = (timezone.now() + timedelta(days=1)).date()
        fields = {
            "student": str(self.student.pk),
            "weekday": str(Weekday.TUESDAY),
            "time_local": "17:00:00",
            "duration_minutes": str(Duration.SHORT),
            "mode": Mode.ONLINE,
            "active_from": day.isoformat(),
            "active_until": "",
            "is_active": "on",
        }
        fields.update(overrides)
        return fields

    def test_series_pages_open(self):
        for name in [
            "admin:core_lessonseries_changelist",
            "admin:core_lessonseries_add",
        ]:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_sixty_minutes_are_left_only_in_old_series(self):
        new = self.client.get(reverse("admin:core_lessonseries_add"))
        self.assertNotContains(new, '<option value="60"')

        old = make_series(self.student, duration_minutes=Duration.OLD_HOUR)
        page = self.client.get(
            reverse("admin:core_lessonseries_change", args=[old.pk])
        )
        self.assertContains(page, '<option value="60" selected>')

    def test_creating_a_series_builds_the_lessons(self):
        response = self.client.post(
            reverse("admin:core_lessonseries_add"), self.series_fields()
        )

        self.assertEqual(response.status_code, 302)
        series = LessonSeries.objects.get(student=self.student)
        # Ждать ночного extend_schedule не нужно: уроки уже есть.
        lessons = Lesson.objects.filter(series=series)
        self.assertTrue(lessons.exists())
        self.assertTrue(all(x.status == LessonStatus.PLANNED for x in lessons))
        self.assertTrue(all(x.student == self.student for x in lessons))

    def test_nightly_task_adds_nothing_after_the_admin_already_built_them(self):
        self.client.post(
            reverse("admin:core_lessonseries_add"), self.series_fields()
        )
        before = Lesson.objects.count()

        self.assertEqual(services.extend_schedule(), 0)
        self.assertEqual(Lesson.objects.count(), before)

    def test_deactivating_a_series_removes_future_lessons(self):
        self.client.post(
            reverse("admin:core_lessonseries_add"), self.series_fields()
        )
        series = LessonSeries.objects.get(student=self.student)
        self.assertTrue(Lesson.objects.filter(series=series).exists())

        fields = self.series_fields()
        fields.pop("is_active")
        self.client.post(
            reverse("admin:core_lessonseries_change", args=[series.pk]), fields
        )

        self.assertFalse(
            Lesson.objects.filter(series=series, status=LessonStatus.PLANNED).exists()
        )

    def test_student_field_offers_students(self):
        response = self.client.get(reverse("admin:core_lessonseries_add"))
        self.assertContains(response, 'name="student"')


class AdminStaticTests(TestCase):
    """Статика админки. Без неё половина полей в админке мертва.

    Собственных стилей и скриптов у сайта нет — лендинг и кабинет берут всё с
    CDN, — поэтому неработающий /static/ долго никак себя не проявлял. А в
    админке на нём держится select2, и без него поле с автодополнением
    («Ученик» у серии занятий и у урока) превращается в пустой список: в самом
    html вариантов нет, они подгружаются скриптом.

    Отдаёт файлы whitenoise — мидлварь внутри приложения, а не сервер снаружи.
    Тесты идут с DEBUG=False, поэтому проверка заодно ловит и забытый
    collectstatic: в этом режиме whitenoise берёт файлы только из STATIC_ROOT,
    который наполняется при сборке образа.
    """

    def test_autocomplete_script_is_where_admin_asks_for_it(self):
        self.assertIsNotNone(finders.find("admin/js/autocomplete.js"))

    def test_static_is_served(self):
        """/static/ отдаёт файл, а не 404 — и без всякого nginx."""
        response = self.client.get(f"{settings.STATIC_URL}admin/js/autocomplete.js")

        self.assertEqual(response.status_code, 200)

    def test_static_url_carries_a_fingerprint(self):
        """Имя файла зависит от содержимого — значит, кэш браузера не соврёт."""
        url = staticfiles_storage.url("admin/js/autocomplete.js")

        self.assertNotEqual(url, f"{settings.STATIC_URL}admin/js/autocomplete.js")
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_student_autocomplete_answers_for_a_series(self):
        """Тот самый запрос, который шлёт select2, когда ищут ученика.

        Отвечает на него админка пользователя, а не серии: без search_fields
        у UserAdmin поиск молча вернул бы пусто.
        """
        tutor = make_tutor(email="static@test.local", is_staff=True, is_superuser=True)
        student = make_student(email="poisk@test.local", full_name="Анна Соколова")
        self.client.force_login(tutor)

        for model in ("lessonseries", "lesson"):
            with self.subTest(model=model):
                response = self.client.get(
                    reverse("admin:autocomplete"),
                    {
                        "app_label": "core",
                        "model_name": model,
                        "field_name": "student",
                        "term": "Анна",
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [row["id"] for row in response.json()["results"]],
                    [str(student.pk)],
                )
