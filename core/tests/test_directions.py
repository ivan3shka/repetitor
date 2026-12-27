"""Страницы направлений, заявка с них и перенос текстов на сервер."""

import io
import json
from unittest.mock import patch

from django.conf import settings
from django.core.management import CommandError, call_command
from django.template.loader import render_to_string
from django.urls import reverse

from core.choices import ContactType
from core.exams import EXAMS
from core.exams.base import SOURCE_URL
from core.management.commands.landing_content import load_landing, save_landing
from core.models import (
    Direction,
    FaqItem,
    Lead,
    Notification,
    SiteSettings,
)
from core.tests.base import TestCase
from core.tests.factories import make_tutor

DEMO = settings.BASE_DIR / "core/fixtures/landing_demo.json"


def demo_content():
    return json.loads(DEMO.read_text(encoding="utf-8"))


class DirectionPageTests(TestCase):
    def setUp(self):
        super().setUp()
        load_landing(demo_content())

    def test_each_page_has_its_own_title_price_and_questions(self):
        oge = self.client.get("/ru/oge/")
        self.assertContains(oge, "ОГЭ по математике без паники")
        self.assertContains(oge, ">1200</span>")
        self.assertContains(oge, "за академический час")
        self.assertContains(oge, "Когда экзамен?")
        self.assertNotContains(oge, "Ребёнку нет 13 лет")
        # Общий вопрос есть на обеих страницах.
        self.assertContains(oge, "Как проходит первое занятие?")

        school = self.client.get("/ru/school/")
        self.assertContains(school, "Школьная математика понятным языком")
        self.assertContains(school, "USD</span>")
        self.assertContains(school, "Ребёнку нет 13 лет")
        self.assertContains(school, "Как проходит первое занятие?")
        self.assertNotContains(school, "Когда экзамен?")

    def test_own_questions_go_before_the_common_ones(self):
        questions = list(self.client.get("/ru/oge/").context["faq_items"])
        own = [item.direction_id is not None for item in questions]
        self.assertEqual(own, sorted(own, reverse=True))

    def test_home_links_to_pages_and_hides_their_questions(self):
        home = self.client.get("/ru/")
        self.assertContains(home, 'href="/ru/oge/"')
        self.assertContains(home, 'href="/ru/school/"')
        self.assertNotContains(home, "Когда экзамен?")

    def test_without_own_price_the_common_one_is_shown(self):
        Direction.objects.update(price_hour=None)
        SiteSettings.objects.update(price_hour_usd=17)
        for url in ("/ru/", "/ru/oge/"):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), ">17</span>")

    def test_own_prices_are_not_mixed_on_the_home_page(self):
        home = self.client.get("/ru/")
        self.assertContains(home, "цена зависит от программы")
        # Крупная цифра на главной одна: бесплатное первое занятие.
        self.assertEqual(home.content.decode().count("display-price"), 1)

    def test_unknown_address_is_404_and_login_is_not_shadowed(self):
        self.assertEqual(self.client.get("/ru/net-takogo/").status_code, 404)
        Direction.objects.create(title_ru="Хитрый адрес", slug="login")
        self.assertNotContains(self.client.get("/ru/login/"), "Хитрый адрес")

    def test_short_link_without_language_works(self):
        response = self.client.get("/oge/")
        self.assertRedirects(response, "/ru/oge/")

    def test_spanish_pages_have_no_russian_text(self):
        from core.tests.test_landing import SpanishInterfaceTests

        SiteSettings.objects.update(owner_name="Alexey")
        for url in ("/es/", "/es/oge/", "/es/oge-informatics/", "/es/school/"):
            with self.subTest(url=url):
                SpanishInterfaceTests.assert_no_cyrillic(self, url)


class ExamMapTests(TestCase):
    def setUp(self):
        super().setUp()
        load_landing(demo_content())

    def pages(self):
        """Каждая карта и страница, на которой она стоит."""
        for slug, exam in EXAMS.items():
            with self.subTest(slug=slug):
                yield exam, self.client.get(f"/ru/{slug}/").content.decode()

    def test_map_is_closed_until_it_is_clicked(self):
        for _exam, page in self.pages():
            self.assertIn('<details class="exam" data-exam>', page)

    def test_every_number_opens_its_own_task(self):
        for exam, page in self.pages():
            numbers = [task.number for task in exam.tasks]
            self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
            for number in numbers:
                self.assertEqual(page.count(f'href="#task-{number}"'), 1, number)
                self.assertEqual(page.count(f'id="task-{number}"'), 1, number)
            self.assertEqual(page.count("data-ask="), len(numbers))

    def test_button_names_the_task_in_the_request(self):
        for slug, text in {
            "oge": "Хочу разобрать задание 16 из демоверсии ОГЭ 2024: Хорда окружности",
            "oge-informatics": "Хочу разобрать задание 15 из демоверсии ОГЭ 2027: "
            "Робот на лестнице",
        }.items():
            with self.subTest(slug=slug):
                self.assertContains(self.client.get(f"/ru/{slug}/"), text)

    def test_every_task_names_its_year_and_source(self):
        for exam, page in self.pages():
            self.assertEqual(page.count(f'href="{SOURCE_URL}"'), len(exam.tasks))
            for task in exam.tasks:
                self.assertIn(
                    f"Демоверсия ОГЭ {task.year} года, задание {task.number}</a>", page
                )

    def test_points_add_up_to_the_scale(self):
        """Сумма баллов за задания — это верх шкалы, а отметки идут без дыр."""
        for slug, best in {"oge": 31, "oge-informatics": 21}.items():
            exam = EXAMS[slug]
            with self.subTest(slug=slug):
                self.assertEqual(sum(task.points for task in exam.tasks), best)
                self.assertEqual(exam.scale[0].low, 0)
                self.assertEqual(exam.scale[-1].high, best)
                for lower, upper in zip(exam.scale, exam.scale[1:]):
                    self.assertEqual(lower.high + 1, upper.low)

    def test_computer_tasks_and_their_points_are_marked(self):
        page = self.client.get("/ru/oge-informatics/").content.decode()
        self.assertEqual(page.count("exam-cell-geo"), 6)
        self.assertEqual(page.count("3 балла"), 1)

    def test_every_figure_is_drawn(self):
        for slug, exam in EXAMS.items():
            for name in {task.figure for task in exam.tasks} - {""}:
                with self.subTest(slug=slug, name=name):
                    figure = render_to_string(
                        "landing/partials/exam_figure.html", {"name": name}
                    )
                    self.assertRegex(figure, "<(svg|table|pre|ol)")

    def test_cover_picture_matches_the_subject(self):
        self.assertContains(self.client.get("/ru/oge-informatics/"), "data-bits")
        for url in ("/ru/", "/ru/oge/", "/ru/school/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "data-proof")
                self.assertNotContains(response, "data-bits")

    def test_other_pages_have_no_exam(self):
        for url in ("/ru/", "/ru/school/"):
            with self.subTest(url=url):
                self.assertNotContains(self.client.get(url), "data-exam")

    def test_site_does_not_name_a_region(self):
        for url in ("/ru/", "/ru/school/", "/es/", "/es/school/"):
            page = self.client.get(url).content.decode()
            for word in ("США", "американ", "EE. UU.", "Estados Unidos"):
                with self.subTest(url=url, word=word):
                    self.assertNotIn(word, page)


class DirectionLeadTests(TestCase):
    def setUp(self):
        super().setUp()
        make_tutor()
        load_landing(demo_content())
        self.oge = Direction.objects.get(slug="oge")
        self.payload = {
            "name": "Мария",
            "contact_type": ContactType.VK,
            "contact": "vk.com/maria",
            "consent": "on",
        }

    def test_page_selects_its_direction_in_the_form(self):
        response = self.client.get("/ru/oge/")
        self.assertContains(response, f'<option value="{self.oge.pk}" selected>')

    def test_tutor_sees_the_direction_in_the_message(self):
        self.client.post(reverse("lead_create"), dict(self.payload, direction=self.oge.pk))
        self.assertEqual(Lead.objects.get().direction, self.oge)
        text = Notification.objects.get().text
        self.assertIn("Подготовка к ОГЭ", text)
        self.assertIn("ВКонтакте: vk.com/maria", text)

    def test_direction_is_optional(self):
        self.client.post(reverse("lead_create"), self.payload)
        self.assertIsNone(Lead.objects.get().direction)

    def test_direction_without_a_page_cannot_be_sent(self):
        hidden = Direction.objects.create(title_ru="Без страницы")
        self.client.post(reverse("lead_create"), dict(self.payload, direction=hidden.pk))
        self.assertEqual(Lead.objects.count(), 0)


class SearchEngineTests(TestCase):
    def setUp(self):
        super().setUp()
        load_landing(demo_content())

    def test_robots_points_to_the_sitemap(self):
        response = self.client.get("/robots.txt")
        self.assertContains(response, "Sitemap: http://testserver/sitemap.xml")
        self.assertContains(response, "Disallow: /*/cabinet/")

    def test_sitemap_lists_pages_that_open(self):
        body = self.client.get("/sitemap.xml").content.decode()
        for path in ("/ru/", "/es/", "/ru/oge/", "/es/school/", "/ru/privacy/"):
            with self.subTest(path=path):
                self.assertIn(f"<loc>http://testserver{path}</loc>", body)
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_page_names_itself_and_the_other_language(self):
        response = self.client.get("/ru/oge/")
        self.assertContains(response, 'rel="canonical" href="http://testserver/ru/oge/"')
        self.assertContains(response, 'hreflang="es" href="http://testserver/es/oge/"')
        self.assertContains(response, 'property="og:image"')


class LandingContentTests(TestCase):
    def test_saved_text_loads_back_the_same(self):
        load_landing(demo_content())
        saved = save_landing()
        FaqItem.objects.all().delete()
        Direction.objects.all().delete()
        SiteSettings.objects.update(owner_name="Другой", vk_url="")

        load_landing(json.loads(json.dumps(saved, default=str)))
        self.assertEqual(save_landing(), saved)

    def test_second_load_makes_no_copies_and_keeps_leads(self):
        load_landing(demo_content())
        oge = Direction.objects.get(slug="oge")
        lead = Lead.objects.create(name="Мария", contact="@maria", direction=oge)

        load_landing(demo_content())
        self.assertEqual(Direction.objects.count(), 3)
        lead.refresh_from_db()
        self.assertEqual(lead.direction, oge)

    def test_directions_without_a_page_do_not_merge(self):
        content = demo_content()
        content["directions"] += [{"title_ru": "Раз"}, {"title_ru": "Два"}]
        load_landing(content)
        self.assertEqual(Direction.objects.count(), 5)

    def test_broken_file_changes_nothing(self):
        load_landing(demo_content())
        before = save_landing()
        broken = demo_content()
        broken["settings"]["owner_name"] = "Не должно сохраниться"
        broken["faq"][0]["direction"] = "net-takogo"
        for text in (json.dumps(broken), "не json", "{}"):
            with self.subTest(text=text[:10]), patch("sys.stdin", io.StringIO(text)):
                with self.assertRaises(CommandError):
                    call_command("landing_content", "load")
                self.assertEqual(save_landing(), before)

    def test_file_has_no_accounts(self):
        make_tutor(email="secret@test.local")
        load_landing(demo_content())
        out = io.StringIO()
        call_command("landing_content", "save", stdout=out)
        self.assertNotIn("secret@test.local", out.getvalue())
        self.assertNotIn("tutor", json.loads(out.getvalue())["settings"])
