from datetime import timedelta

from django.urls import reverse

from core import services
from core.choices import RequestStatus
from core.models import Direction, FaqItem, Lead, SiteSettings
from core.tests.base import TestCase
from core.tests.factories import make_hold, make_lesson, make_student, make_tutor


class AdminPagesTests(TestCase):
    def setUp(self):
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
