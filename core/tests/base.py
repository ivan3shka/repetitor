"""Общая база для тестов."""

import shutil
import tempfile

from django.conf import settings
from django.test import TestCase as DjangoTestCase, override_settings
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


class MediaTestCase(TestCase):
    """TestCase для тестов с загрузкой файлов.

    MEDIA_ROOT подменяется на временный каталог: иначе тесты насыпали бы
    файлов в ./media проекта, и каждый прогон оставлял бы мусор.
    """

    def setUp(self):
        super().setUp()
        media_root = tempfile.mkdtemp(prefix="test-media-")
        override = override_settings(MEDIA_ROOT=media_root)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
