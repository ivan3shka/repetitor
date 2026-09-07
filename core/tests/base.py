"""Общая база для тестов."""

from django.conf import settings
from django.test import TestCase as DjangoTestCase
from django.utils import translation


class TestCase(DjangoTestCase):
    """Обычный TestCase, только с чистым языком на старте.

    Активный язык — состояние потока. LocaleMiddleware ставит его на каждый
    запрос и обратно не убирает, поэтому язык последнего запроса протекает
    в следующий тест: reverse() начинает выдавать /es/ там, где тест ждёт
    /ru/, и падения зависят от порядка запуска. Здесь язык возвращается
    к LANGUAGE_CODE перед каждым тестом и после него.
    """

    def setUp(self):
        super().setUp()
        translation.activate(settings.LANGUAGE_CODE)
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)
