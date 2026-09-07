"""Ночная достройка расписания по сериям занятий (§5 ТЗ). Вешается на cron."""

from django.core.management.base import BaseCommand

from core import services


class Command(BaseCommand):
    help = (
        "Создаёт уроки по активным сериям на четыре недели вперёд. Запускать "
        "можно сколько угодно раз: повторный запуск ничего не создаёт, а "
        "отменённые и перенесённые уроки не воскресают."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--weeks",
            type=int,
            default=None,
            help="На сколько недель вперёд смотреть. По умолчанию 4, как в ТЗ.",
        )

    def handle(self, *args, **options):
        weeks = options["weeks"]
        if weeks is not None and weeks < 1:
            self.stderr.write("--weeks должно быть не меньше 1")
            return
        created = services.extend_schedule(weeks=weeks)
        self.stdout.write(f"Создано уроков: {created}")
