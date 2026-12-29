import re

from django.test import override_settings
from django.urls import reverse

from core import services
from core.choices import ActionKind, ContactType, Language
from core.models import Direction, FaqItem, Lead, Notification, Review, SiteSettings
from core.templatetags.landing import text_blocks, tidy
from core.tests.base import TestCase
from core.tests.factories import make_student, make_tutor


class LandingPageTests(TestCase):
    def setUp(self):
        super().setUp()
        settings_obj = SiteSettings.load()
        settings_obj.owner_name = "Алексей Демидов"
        settings_obj.hero_title_ru = "Математика без зубрёжки"
        settings_obj.hero_title_es = "Matemática sin memorizar"
        settings_obj.price_hour_usd = 25
        settings_obj.save()

    def test_landing_answers_200_in_russian(self):
        response = self.client.get("/ru/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Математика без зубрёжки")

    def test_landing_answers_200_in_spanish(self):
        response = self.client.get("/es/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Matemática sin memorizar")

    def test_root_redirects_to_a_language(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertIn(response["Location"], ["/ru/", "/es/"])

    def test_all_sections_are_on_the_page(self):
        response = self.client.get("/ru/")
        for anchor in ["about", "directions", "process", "cabinet", "price", "faq", "lead"]:
            self.assertContains(response, f'id="{anchor}"')

    def test_reviews_section_waits_for_the_first_review(self):
        """Пустой раздел отзывов говорит посетителю только «учеников ещё нет»."""
        response = self.client.get("/ru/")
        self.assertNotContains(response, "#reviews")
        self.assertNotContains(response, 'id="reviews"')

        Review.objects.create(
            student=make_student(), rating=5, text="Спасибо", is_published=True
        )
        response = self.client.get("/ru/")
        self.assertContains(response, "#reviews")
        self.assertContains(response, 'id="reviews"')

    def test_content_comes_from_the_database(self):
        Direction.objects.create(title_ru="Олимпиады", title_es="Olimpiadas", order=0)
        FaqItem.objects.create(
            question_ru="Как проходит первое занятие?",
            question_es="¿Cómo es la primera clase?",
            answer_ru="Час на диагностику.",
            answer_es="Una hora de diagnóstico.",
            order=0,
        )

        russian = self.client.get("/ru/")
        self.assertContains(russian, "Олимпиады")
        self.assertContains(russian, "Как проходит первое занятие?")

        spanish = self.client.get("/es/")
        self.assertContains(spanish, "Olimpiadas")
        self.assertContains(spanish, "¿Cómo es la primera clase?")

    def test_only_published_reviews_are_shown(self):
        student = make_student()
        Review.objects.create(
            student=student,
            rating=5,
            text="Виден на сайте",
            is_published=True,
            display_signature="Мама Ани",
        )
        Review.objects.create(
            student=student, rating=4, text="Ещё не проверен", is_published=False
        )

        response = self.client.get("/ru/")
        self.assertContains(response, "Виден на сайте")
        self.assertNotContains(response, "Ещё не проверен")
        # Оценка на сайте не показывается.
        self.assertNotContains(response, "5/5")

    def test_form_hides_when_enrollment_is_closed(self):
        settings_obj = SiteSettings.load()
        settings_obj.is_accepting_students = False
        settings_obj.save()

        response = self.client.get("/ru/")
        self.assertNotContains(response, 'id="lead-form"')

    def test_language_switcher_offers_the_other_language(self):
        """Переключатель — форма: у гостя выбор уходит в куку, у своего в профиль."""
        response = self.client.get("/ru/")
        self.assertContains(response, 'action="/ru/language/"')
        self.assertContains(response, 'name="language" value="es"')
        self.assertContains(response, 'name="next" value="/ru/"')


class PrivacyPageTests(TestCase):
    def test_privacy_opens_in_both_languages(self):
        for url in ["/ru/privacy/", "/es/privacy/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_spanish_version_has_spanish_text(self):
        response = self.client.get("/es/privacy/")
        self.assertContains(response, "Qué datos se recopilan")
        self.assertNotContains(response, "Какие данные собираются")

    def test_draft_mark_stays_until_the_owner_fills_everything(self):
        full = {"ru": "Аргентина", "es": "Argentina"}
        none = {"ru": "", "es": ""}
        half = {"ru": "Аргентина", "es": ""}
        for address, server, is_draft in (
            (none, none, True),
            (full, half, True),
            (half, full, True),
            (none, full, True),
            (full, full, False),
        ):
            with (
                self.subTest(address=address, server=server),
                override_settings(PRIVACY_ADDRESS=address, PRIVACY_SERVER=server),
            ):
                pages = [
                    self.client.get(url).content.decode()
                    for url in ("/ru/privacy/", "/es/privacy/")
                ]
                self.assertEqual("Черновик" in pages[0], is_draft)
                self.assertEqual("Borrador" in pages[1], is_draft)
                # Пустое место видно хотя бы на том языке, который не заполнен.
                gaps = "[указать" in pages[0] or "[completar" in pages[1]
                self.assertEqual(gaps, is_draft)

    def test_both_versions_have_the_same_sections(self):
        """Правят обычно один язык и забывают второй."""
        counts = [
            [response.content.decode().count(tag) for tag in ("<h2", "<li", "<p>")]
            for response in map(self.client.get, ["/ru/privacy/", "/es/privacy/"])
        ]
        self.assertEqual(*counts)


class VkontakteTests(TestCase):
    """Пока у репетитора нет страницы ВКонтакте, её нигде не предлагаем."""

    def test_vk_appears_only_with_the_tutors_own_page(self):
        for vk_url, is_shown in (("", False), ("https://vk.com/tutor", True)):
            SiteSettings.load()
            SiteSettings.objects.update(vk_url=vk_url)
            for url in ("/ru/", "/ru/privacy/"):
                with self.subTest(url=url, vk_url=vk_url):
                    page = self.client.get(url).content.decode()
                    self.assertEqual("ВКонтакте" in page, is_shown)

    def test_vk_request_is_refused_without_the_page(self):
        response = self.client.post(
            reverse("lead_create"),
            {
                "name": "Мария",
                "contact_type": ContactType.VK,
                "contact": "vk.com/maria",
                "consent": "on",
            },
        )
        self.assertIn("contact_type", response.context["form"].errors)


class LeadFormTests(TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("lead_create")
        self.payload = {
            "name": "Мария",
            "contact_type": ContactType.TELEGRAM,
            "contact": "@maria",
            "goal": "Подтянуть геометрию",
            "consent": "on",
        }

    def test_lead_is_saved_to_the_database(self):
        response = self.client.post(self.url, self.payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Lead.objects.count(), 1)

        lead = Lead.objects.get()
        self.assertEqual(lead.name, "Мария")
        self.assertEqual(lead.contact, "@maria")
        self.assertEqual(lead.contact_type, ContactType.TELEGRAM)
        self.assertTrue(lead.consent)
        self.assertFalse(lead.is_processed)

    def test_answer_is_a_thank_you_without_a_full_page(self):
        response = self.client.post(self.url, self.payload)
        self.assertContains(response, "Заявка отправлена")
        # Ответ — кусок страницы для HTMX, а не целый документ.
        self.assertNotContains(response, "<html")

    def test_language_is_taken_from_the_interface(self):
        self.client.post("/es/zayavka/", self.payload)
        self.assertEqual(Lead.objects.get().language, Language.ES)

    def test_lead_without_consent_is_rejected(self):
        payload = dict(self.payload)
        payload.pop("consent")

        response = self.client.post(self.url, payload)

        self.assertEqual(Lead.objects.count(), 0)
        self.assertContains(response, "id=\"lead-form\"")

    def test_grade_is_not_asked_and_goal_is_optional(self):
        response = self.client.get(self.url)
        self.assertNotContains(response, 'name="grade"')
        self.assertContains(response, "Что хочется подтянуть (необязательно)")
        self.client.post(self.url, dict(self.payload, goal=""))
        self.assertEqual(Lead.objects.count(), 1)

    def test_lead_without_name_is_rejected(self):
        payload = dict(self.payload, name="")
        self.client.post(self.url, payload)
        self.assertEqual(Lead.objects.count(), 0)


class AboutSectionTests(TestCase):
    """Секция «Обо мне» должна выглядеть целой и без заполненного текста."""

    def setUp(self):
        super().setUp()
        from core.models import CredentialItem

        CredentialItem.objects.create(text_ru="ИТБА", period="2018–2023", order=0)

    def test_without_about_text_the_list_takes_full_width(self):
        response = self.client.get("/ru/")
        self.assertContains(response, "ИТБА")
        # Двухколоночной сетки нет — колонке с текстом нечего показывать.
        self.assertContains(response, 'data-about-layout="wide"')
        self.assertNotContains(response, 'data-about-layout="split"')

    def test_with_about_text_the_section_splits_in_two(self):
        settings_obj = SiteSettings.load()
        settings_obj.about_text_ru = "Преподаю математику школьникам."
        settings_obj.save()

        response = self.client.get("/ru/")
        self.assertContains(response, "Преподаю математику школьникам.")
        self.assertContains(response, 'data-about-layout="split"')

    def test_experience_goes_first_and_apart_from_education(self):
        from core.choices import CredentialSection
        from core.models import CredentialItem

        # Без раздела в списке пустой заголовок «Опыт» не висит.
        self.assertNotContains(self.client.get("/ru/"), ">Опыт</h3>")

        CredentialItem.objects.create(
            text_ru="Помог сдать ОГЭ", order=5, section=CredentialSection.EXPERIENCE
        )
        body = self.client.get("/ru/").content.decode()
        places = [
            body.index(text)
            for text in (">Опыт</h3>", "Помог сдать ОГЭ", ">Образование</h3>", "ИТБА")
        ]
        self.assertEqual(places, sorted(places))
        self.assertContains(self.client.get("/es/"), ">Experiencia</h3>")

    def test_with_text_and_photo_the_photo_gets_its_own_column(self):
        # Файл не нужен: страница выводит только адрес фото.
        settings_obj = SiteSettings.load()
        settings_obj.about_text_ru = "Преподаю математику школьникам."
        settings_obj.about_photo = "site/portrait.jpg"
        settings_obj.save()

        response = self.client.get("/ru/")
        self.assertContains(response, 'data-about-layout="photo"')
        self.assertContains(response, "/media/site/portrait.jpg")
        self.assertContains(response, "Преподаю математику школьникам.")


class TemplateHygieneTests(TestCase):
    """Многострочный {# … #} в Django не работает и утекает в HTML как текст."""

    def test_no_template_comments_leak_into_the_page(self):
        for url in ["/ru/", "/es/", "/ru/privacy/", "/es/privacy/", "/ru/login/"]:
            with self.subTest(url=url):
                body = self.client.get(url).content.decode()
                self.assertNotIn("{#", body)
                self.assertNotIn("{%", body)

    def test_cabinet_pages_are_clean_too(self):
        """Кабинет проверяем отдельно: он под логином и в список выше не попадал."""
        from core.tests.factories import make_lesson, make_student

        student = make_student()
        self.client.force_login(student)
        lesson = make_lesson(student)
        for url in [
            "/ru/cabinet/",
            "/ru/cabinet/schedule/",
            "/ru/cabinet/homework/",
            "/ru/cabinet/feedback/",
            "/ru/cabinet/review/",
            "/ru/cabinet/profile/",
            f"/ru/cabinet/lesson/{lesson.pk}/",
            f"/ru/cabinet/lesson/{lesson.pk}/reschedule/",
            "/ru/password/change/",
        ]:
            with self.subTest(url=url):
                body = self.client.get(url).content.decode()
                self.assertNotIn("{#", body)
                self.assertNotIn("{%", body)


class LeadThrottleTests(TestCase):
    """Ограничение частоты на форму заявки — §13 ТЗ.

    Форма публичная, авторизации нет, и каждая заявка будит репетитора
    отдельным уведомлением. Без порога скрипт заваливает и базу, и телефон.
    """

    def setUp(self):
        super().setUp()
        self.url = reverse("lead_create")
        self.payload = {
            "name": "Мария",
            "contact_type": ContactType.TELEGRAM,
            "contact": "@maria",
            "consent": "on",
        }

    def _send(self, ip="203.0.113.7", **extra):
        return self.client.post(
            self.url, dict(self.payload, **extra), REMOTE_ADDR=ip
        )

    def test_first_leads_go_through(self):
        limit, _window = services.ACTION_LIMITS[ActionKind.LEAD]
        for number in range(limit):
            self._send(name=f"Мария {number}")
        self.assertEqual(Lead.objects.count(), limit)

    def test_the_next_one_is_refused(self):
        limit, _window = services.ACTION_LIMITS[ActionKind.LEAD]
        for number in range(limit):
            self._send(name=f"Мария {number}")

        response = self._send(name="Лишняя")

        self.assertEqual(Lead.objects.count(), limit, "лишняя заявка в базу не легла")
        self.assertContains(response, "Заявка уже отправлена")

    def test_the_tutor_is_not_notified_about_the_refused_lead(self):
        make_tutor()
        limit, _window = services.ACTION_LIMITS[ActionKind.LEAD]
        for number in range(limit + 3):
            self._send(name=f"Мария {number}")
        self.assertEqual(Notification.objects.count(), limit)

    def test_another_visitor_is_not_affected(self):
        limit, _window = services.ACTION_LIMITS[ActionKind.LEAD]
        for number in range(limit):
            self._send(name=f"Мария {number}")

        self._send(ip="203.0.113.200", name="Другой человек")
        self.assertEqual(Lead.objects.count(), limit + 1)

    def test_refused_lead_does_not_extend_the_window(self):
        """Иначе тот, кто долбится, продлевал бы себе замок бесконечно."""
        limit, _window = services.ACTION_LIMITS[ActionKind.LEAD]
        for number in range(limit + 5):
            self._send(name=f"Мария {number}")
        self.assertEqual(services.action_count(ActionKind.LEAD, "203.0.113.7"), limit)


class ClosedEnrollmentTests(TestCase):
    """Спрятанная форма защитой не считается (§13 ТЗ): POST отправит кто угодно."""

    def setUp(self):
        super().setUp()
        settings_obj = SiteSettings.load()
        settings_obj.is_accepting_students = False
        settings_obj.save()
        self.url = reverse("lead_create")
        self.payload = {
            "name": "Мария",
            "contact_type": ContactType.TELEGRAM,
            "contact": "@maria",
            "consent": "on",
        }

    def test_direct_post_is_refused(self):
        response = self.client.post(self.url, self.payload)
        self.assertEqual(Lead.objects.count(), 0)
        self.assertContains(response, "набор закрыт")

    def test_the_tutor_is_not_notified(self):
        make_tutor()
        self.client.post(self.url, self.payload)
        self.assertEqual(Notification.objects.count(), 0)

    def test_with_enrollment_open_the_lead_goes_through(self):
        settings_obj = SiteSettings.load()
        settings_obj.is_accepting_students = True
        settings_obj.save()
        self.client.post(self.url, self.payload)
        self.assertEqual(Lead.objects.count(), 1)


class SecurityHeadersTests(TestCase):
    """X_FRAME_OPTIONS без XFrameOptionsMiddleware — мёртвая настройка.

    Заголовок ставит мидлварь, а не сам параметр. Без неё кабинет
    открывался в чужом iframe, хотя в настройках стояло DENY.
    """

    def test_landing_carries_the_frame_header(self):
        response = self.client.get("/ru/")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")

    def test_cabinet_carries_it_too(self):
        student = make_student()
        self.client.force_login(student)
        response = self.client.get(reverse("cabinet"))
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")


class AdminTextTests(TestCase):
    """Текст из админки набирают в обычном поле — оформляем его при показе."""

    def test_hyphen_between_words_becomes_a_dash(self):
        self.assertEqual(tidy("Понять математику - сделаем"), "Понять математику\u00a0— сделаем")
        self.assertEqual(tidy("2026 -"), "2026\u00a0—")

    def test_ranges_and_compound_words_are_left_alone(self):
        for text in ["2018–2023", "2018-2023", "Физико-математический", ""]:
            with self.subTest(text=text):
                self.assertEqual(tidy(text), text)

    def test_lines_with_a_hyphen_are_gathered_into_one_list(self):
        blocks = text_blocks("Преподаю.\r\n\r\n - Раз\r\n\r\n - Два\r\nИтог")
        self.assertEqual(
            blocks, [{"text": "Преподаю."}, {"points": ["Раз", "Два"]}, {"text": "Итог"}]
        )

    def test_paragraph_is_shown_as_text_and_not_as_a_list(self):
        settings_obj = SiteSettings.load()
        settings_obj.about_text_ru = "Преподаю математику.\n- Закроем пробелы"
        settings_obj.save()
        response = self.client.get("/ru/")
        self.assertContains(response, "<span>Закроем пробелы</span>", html=True)
        self.assertContains(response, "Преподаю математику.</p>")


class SpanishInterfaceTests(TestCase):
    """На /es/ кириллицы быть не должно: половина учеников из Аргентины."""

    def assert_no_cyrillic(self, url):
        body = self.client.get(url).content.decode()
        body = re.sub(r"<!--.*?-->|<script\b.*?</script>", "", body, flags=re.S)
        # Название языка в переключателе остаётся на своём языке.
        body = body.replace("Русский", "")
        self.assertEqual(sorted(set(re.findall(r"[а-яёА-ЯЁ]+", body))), [], url)

    def test_public_pages(self):
        for url in ["/es/", "/es/login/", "/es/privacy/", "/es/zayavka/"]:
            with self.subTest(url=url):
                self.assert_no_cyrillic(url)

    def test_closed_enrollment(self):
        settings_obj = SiteSettings.load()
        settings_obj.is_accepting_students = False
        settings_obj.save()
        self.assert_no_cyrillic("/es/")


class ReviewSignatureTests(TestCase):
    def test_surname_is_not_published(self):
        student = make_student()
        student.full_name = "Анна Соколова"
        student.save()
        Review.objects.create(student=student, rating=5, text="Спасибо", is_published=True)

        response = self.client.get("/ru/")
        self.assertContains(response, "Анна")
        self.assertNotContains(response, "Соколова")
