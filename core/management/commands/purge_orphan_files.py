"""Показать или удалить файлы, которых нет в базе. Запускается руками."""

from django.core.management.base import BaseCommand
from django.utils.formats import localize

from core import services


class Command(BaseCommand):
    help = (
        "Ищет в media/attachments файлы, про которые база не знает. "
        "Без --delete только показывает их."
    )

    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true", help="удалить найденное")

    def handle(self, *args, delete, **options):
        paths = services.orphan_files()
        size = sum(path.stat().st_size for path in paths)
        for path in paths:
            self.stdout.write(str(path))
            if delete:
                path.unlink()
        self.stdout.write(
            f"{'Удалено' if delete else 'Лишних'} файлов: {len(paths)}, "
            f"килобайт: {localize(round(size / 1024, 1))}"
        )
