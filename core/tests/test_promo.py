"""Акция: временная цена с настоящим сроком вместо обычной."""

from datetime import date, datetime
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.urls import reverse

from core import services
from core.choices import ContactType, Currency
from core.models import Direction, Notification, SiteSettings
from core.tests.base import TestCase
from core.tests.factories import make_tutor

MOSCOW = ZoneInfo("Europe/Moscow")


def at(*moment):
    """Заморозить часы на московском времени."""
    return mock.patch(
        "django.utils.timezone.now", return_value=datetime(*moment, tzinfo=MOSCOW)
    )


class PromoTests(TestCase):
    def setUp(self):
        super().setUp()
        site = SiteSettings.load()
        site.promo_price = Decimal("1200")
        site.promo_until = date(2027, 1, 31)
        site.promo_title_ru = "Новогодняя цена"
        site.promo_title_es = "Precio de Año Nuevo"
        site.promo_note_ru = "Цена останется до конца мая."
        site.promo_note_es = "El precio queda hasta fines de mayo."
        site.save()
        for order, slug in enumerate(("oge", "school")):
            Direction.objects.create(
                order=order,
                title_ru=f"Направление {slug}",
                title_es=f"Tema {slug}",
                slug=slug,
                price_hour=2000,
                price_currency=Currency.RUB,
            )

    def page(self, url="/ru/oge/"):
        return " ".join(self.client.get(url).content.decode().split())

    def test_every_page_shows_both_prices_and_the_real_deadline(self):
        with at(2027, 1, 5, 12):
            for url in ("/ru/", "/ru/oge/", "/ru/school/"):
                with self.subTest(url=url):
                    page = self.page(url)
                    self.assertIn("Новогодняя цена", page)
                    self.assertIn(">1200</span>", page)
                    self.assertIn("2000 ₽</s>", page)
                    self.assertIn("по 31 января", page)
                    self.assertIn("С 1 февраля новым ученикам — 2000 ₽.", page)
                    self.assertIn("Экономия 800 ₽ на каждом уроке", page)
                    self.assertIn("Цена останется до конца мая.", page)

    def test_rouble_sign_is_not_torn_from_the_number(self):
        with at(2027, 1, 5, 12):
            page = self.client.get("/ru/oge/").content.decode()
        self.assertIn("— 2000\u00a0₽.", page)

    def test_spanish_page(self):
        with at(2027, 1, 5, 12):
            page = self.page("/es/oge/")
        self.assertIn("Precio de Año Nuevo", page)
        self.assertIn("hasta el 31 de enero", page)
        self.assertIn("Desde el 1 de febrero", page)

    def test_last_day_lasts_until_midnight_in_moscow(self):
        with at(2027, 1, 31, 23, 59):
            self.assertIn("сегодня последний день", self.page())
        with at(2027, 2, 1, 0, 0):
            page = self.page()
        self.assertIn(">2000</span>", page)
        for word in (">1200<", "1200 ₽", "Новогодняя", "</s>", "promo-"):
            with self.subTest(word=word):
                self.assertNotIn(word, page)

    def test_price_that_is_not_higher_is_never_crossed_out(self):
        Direction.objects.filter(slug="oge").update(price_hour=1200)
        with at(2027, 1, 5, 12):
            self.assertNotIn("promo-", self.page())

    def test_dollar_price_is_not_replaced(self):
        Direction.objects.filter(slug="school").update(price_currency=Currency.USD)
        with at(2027, 1, 5, 12):
            self.assertNotIn("promo-", self.page("/ru/school/"))
            # Цены разные — на главной ссылки на страницы, а не одна из цифр.
            self.assertIn("цена зависит от программы", self.page("/ru/"))

    def test_without_promo_the_common_price_is_on_the_home_page(self):
        SiteSettings.objects.update(promo_price=None)
        page = self.page("/ru/")
        self.assertIn(">2000</span>", page)
        for trace in ("promo-", "</s>", "Экономия"):
            with self.subTest(trace=trace):
                self.assertNotIn(trace, page)

    def test_button_under_the_price_does_not_depend_on_the_promo(self):
        button = "Начать с бесплатного занятия"
        with at(2027, 1, 5, 12):
            self.assertEqual(self.page().count(button), 1)
        SiteSettings.objects.update(promo_price=None)
        self.assertEqual(self.page().count(button), 1)
        SiteSettings.objects.update(is_accepting_students=False)
        self.assertNotIn(button, self.page())

    def test_price_is_named_an_academic_hour(self):
        """Просто «час» значил бы 60 минут, а занятие короче."""
        for moment in ((2027, 1, 5, 12), (2027, 2, 5, 12)):
            with self.subTest(moment=moment), at(*moment):
                self.assertIn("за академический час", self.page())
                self.assertNotIn("/ час", self.page())
                self.assertIn("por hora académica", self.page("/es/oge/"))

    def test_promo_must_have_an_end(self):
        site = SiteSettings.load()
        site.promo_until = None
        with self.assertRaises(ValidationError) as caught:
            site.clean()
        self.assertIn("promo_until", caught.exception.message_dict)
        # И даже если такая запись попала в базу, вечной скидки на сайте нет.
        self.assertIsNone(services.current_promo(site))

    def test_tutor_sees_the_promised_price_in_the_request(self):
        make_tutor()
        payload = {
            "name": "Мария",
            "contact_type": ContactType.TELEGRAM,
            "contact": "@maria",
            "consent": "on",
            "direction": Direction.objects.get(slug="oge").pk,
        }
        with at(2027, 1, 31, 20):
            self.client.post(reverse("lead_create"), payload)
        with at(2027, 2, 1, 20):
            self.client.post(reverse("lead_create"), dict(payload, name="Пётр"))
        first, second = Notification.objects.order_by("id")
        self.assertIn("Цена по акции: 1200 ₽", first.text)
        self.assertNotIn("Цена по акции", second.text)
