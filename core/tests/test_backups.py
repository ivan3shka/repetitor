import os
import tempfile
import time
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse

from core import telegram
from core.tests.base import TestCase
from core.tests.factories import make_tutor


class BackupTests(TestCase):
    """Доставка готовых копий: что ушло — удалено, что нет — ждёт."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "outbox").mkdir()
        (self.root / "daily").mkdir()
        override = override_settings(BACKUP_DIR=str(self.root))
        override.enable()
        self.addCleanup(override.disable)
        self.tutor = make_tutor(telegram_id=700)

    def put(self, name):
        path = self.root / "outbox" / name
        path.write_bytes(b"data")
        return path

    def run_command(self, *args, error=""):
        out, err = StringIO(), StringIO()
        with (
            patch.object(telegram, "send_document", return_value=error) as document,
            patch.object(telegram, "send_message", return_value="") as message,
        ):
            call_command("send_backups", *args, stdout=out, stderr=err)
        return document, message, out.getvalue() + err.getvalue()

    def test_sent_file_leaves_the_outbox(self):
        path = self.put("db.gpg")
        unfinished = self.put(".media.gpg.part-aa")

        document, _message, _text = self.run_command()

        document.assert_called_once()
        self.assertEqual(document.call_args.args, (700, path))
        self.assertFalse(path.exists())
        self.assertTrue(unfinished.exists(), "недописанный файл не трогаем")

    def test_failed_file_waits_for_the_next_run(self):
        path = self.put("db.gpg")
        _document, _message, text = self.run_command(error="сеть отвалилась")
        self.assertTrue(path.exists())
        self.assertIn("сеть отвалилась", text)

    def test_without_telegram_nothing_is_sent(self):
        self.tutor.telegram_id = None
        self.tutor.save(update_fields=["telegram_id"])
        path = self.put("db.gpg")
        document, _message, _text = self.run_command()
        document.assert_not_called()
        self.assertTrue(path.exists())

    def test_stale_backup_raises_an_alarm(self):
        dump = self.root / "daily" / "db-1.dump.gpg"
        _document, message, _text = self.run_command("--check")
        message.assert_called_once()

        dump.write_bytes(b"data")
        _document, message, _text = self.run_command("--check")
        message.assert_not_called()

        old = time.time() - 27 * 60 * 60
        os.utime(dump, (old, old))
        _document, message, _text = self.run_command("--check")
        message.assert_called_once()

    @override_settings(BACKUP_DIR="")
    def test_development_machine_stays_silent(self):
        for args in ([], ["--check"]):
            document, message, text = self.run_command(*args)
            document.assert_not_called()
            message.assert_not_called()
            self.assertEqual(text, "")

    @override_settings(TELEGRAM_BOT_TOKEN="1:test")
    def test_document_request_carries_the_file(self):
        path = self.put("db.gpg")
        with patch.object(telegram.urllib.request, "urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = (
                b'{"ok": true}'
            )
            self.assertEqual(telegram.send_document(700, path, "Бэкап"), "")
        request = urlopen.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/sendDocument"))
        for part in (b'name="chat_id"\r\n\r\n700\r\n', b'filename="db.gpg"', b"\r\ndata\r\n"):
            self.assertIn(part, request.data)


class BehindProxyTests(TestCase):
    """Форма за nginx: снаружи https, до приложения доходит http."""

    @override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"))
    def test_https_origin_is_trusted(self):
        client = Client(enforce_csrf_checks=True)
        url = reverse("login")
        client.get(url, headers={"x-forwarded-proto": "https"})
        data = {
            "username": "no@test.local",
            "password": "bad",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        }
        for proto, status in (("https", 200), ("http", 403)):
            with self.subTest(proto=proto):
                response = client.post(
                    url,
                    data,
                    headers={
                        "host": "testserver",
                        "origin": "https://testserver",
                        "x-forwarded-proto": proto,
                    },
                )
                self.assertEqual(response.status_code, status)
