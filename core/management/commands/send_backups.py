"""Отправить свежие бэкапы в Telegram. Зовётся из deploy/crontab."""

from django.core.management.base import BaseCommand

from core import backups


class Command(BaseCommand):
    help = "Отправляет зашифрованные бэкапы репетитору в Telegram"

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="не отправлять, а предупредить, если свежего бэкапа нет",
        )

    def handle(self, *args, check, **options):
        if check:
            warning = backups.warn_if_stale()
            if warning:
                self.stderr.write(warning)
            return
        sent, errors = backups.deliver()
        if sent:
            self.stdout.write(f"Бэкапы: отправлено файлов — {sent}")
        for error in errors:
            self.stderr.write(f"Бэкап не отправлен. {error}")
