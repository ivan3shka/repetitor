"""Чистка старых записей о неудачных входах. Вешается на cron."""

from datetime import timedelta

from django.core.management.base import BaseCommand

from core import services


class Command(BaseCommand):
    help = (
        "Удаляет записи о неудачных попытках входа старше указанного срока. "
        "На ограничение частоты не влияет: оно смотрит только на последние "
        "15 минут. Сутки истории оставляем, чтобы было видно перебор."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--hours",
            type=int,
            default=24,
            help="Сколько часов истории оставить. По умолчанию 24.",
        )

    def handle(self, *args, **options):
        hours = options["hours"]
        if hours < 1:
            self.stderr.write("--hours должно быть не меньше 1")
            return
        deleted = services.purge_login_attempts(timedelta(hours=hours))
        self.stdout.write(f"Удалено записей о неудачных входах: {deleted}")
