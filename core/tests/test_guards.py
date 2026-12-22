from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key
from django.test import SimpleTestCase

from config.guards import require_safe_settings


class SafeSettingsTests(SimpleTestCase):
    """На сервере сайт не поднимается с секретами из образца."""

    def check(self, **changes):
        values = {
            "secret_key": get_random_secret_key(),
            "allowed_hosts": ["example.duckdns.org"],
            "db_password": "dlinnyj-sluchajnyj-parol",
        }
        require_safe_settings(**{**values, **changes})

    def test_real_values_pass(self):
        self.check()

    def test_sample_values_are_refused(self):
        for changes in [
            {"secret_key": "change-me"},
            {"secret_key": "build-only"},
            {"secret_key": ""},
            {"secret_key": "x" * 49},
            {"allowed_hosts": []},
            {"allowed_hosts": ["*"]},
            {"db_password": ""},
            {"db_password": "repetitor"},
        ]:
            with self.subTest(**changes), self.assertRaises(ImproperlyConfigured):
                self.check(**changes)

    def test_all_problems_are_listed_at_once(self):
        with self.assertRaises(ImproperlyConfigured) as caught:
            self.check(secret_key="change-me", allowed_hosts=[], db_password="")
        for name in ["SECRET_KEY", "ALLOWED_HOSTS", "DATABASE_URL"]:
            self.assertIn(name, str(caught.exception))


class SampleFilesTests(SimpleTestCase):
    def test_bot_token_is_not_in_the_samples(self):
        """Образцы лежат в git: токен оттуда уже однажды пришлось отзывать."""
        for name in [".env.example", ".env.production.example"]:
            with self.subTest(name=name):
                text = Path(settings.BASE_DIR, name).read_text()
                self.assertIn("TELEGRAM_BOT_TOKEN=\n", text)
