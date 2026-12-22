"""Обёртка для задач из crontab: ночная задача упала — репетитор узнает.

Django печатает ошибку команды в консоль мимо логов, поэтому без обёртки её
видно, только если специально заглянуть в логи контейнера.
"""

import logging

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Запускает команду и сообщает репетитору, если она упала"

    def add_arguments(self, parser):
        parser.add_argument("task", help="Имя команды, например extend_schedule")
        parser.add_argument("--check", action="store_true", help="Для send_backups")

    def handle(self, *args, **options):
        task = options["task"]
        arguments = ["--check"] if options["check"] else []
        try:
            call_command(task, *arguments, stdout=self.stdout, stderr=self.stderr)
        except Exception as error:
            logger.exception("Задача %s упала", task)
            raise CommandError(f"Задача {task} упала") from error
