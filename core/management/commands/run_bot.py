"""Запуск Telegram-бота: python manage.py run_bot.

Команда, а не отдельный скрипт: так Django настраивается ровно так же, как
у сайта — те же настройки, та же база, тот же .env.
"""

from django.core.management.base import BaseCommand

from bot.main import run


class Command(BaseCommand):
    help = "Запускает Telegram-бота в режиме long polling."

    def handle(self, *args, **options):
        run()
