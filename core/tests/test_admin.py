from django.urls import reverse

from core.models import Direction, FaqItem, Lead, SiteSettings
from core.tests.base import TestCase
from core.tests.factories import make_tutor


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
