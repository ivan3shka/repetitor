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
        window = timedelta(hours=hours)
        deleted = services.purge_login_attempts(window)
        self.stdout.write(f"Удалено записей о неудачных входах: {deleted}")
        # Отметки частоты живут в другой таблице, но стареют так же и чистить
        # их больше некому — иначе она растёт без конца.
        actions = services.purge_action_attempts(window)
        self.stdout.write(f"Удалено отметок частоты: {actions}")
