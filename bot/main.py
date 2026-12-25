"""Сборка диспетчера и запуск long polling. §2 ТЗ.

Отдельный процесс с тем же образом и той же базой, что и сайт. Вебхук не
используем: он требует внешнего https-адреса на каждый апдейт, а long polling
работает и на домашней машине, и за nginx одинаково.
"""

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from django.conf import settings

from bot import errors
from bot.context import UserMiddleware
from bot.db import DatabaseMiddleware
from bot.flood import FloodMiddleware
from bot.handlers import ROUTERS
from bot.handlers.feedback import resume_drafts

logger = logging.getLogger(__name__)

# Сколько апдейтов обрабатываем одновременно. Остальные ждут своей очереди у
# телеграма, а не в памяти бота.
TASKS_AT_ONCE = 30


def build_dispatcher():
    """Диспетчер со всеми роутерами. Отдельной функцией — её зовут тесты.

    Состояния шагов (отзыв, выбор домашки) лежат в памяти процесса: они живут
    минуты, и переживать перезапуск им незачем. Всё, что должно сохраниться,
    лежит в базе.
    """
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.update.outer_middleware(FloodMiddleware())
    # Порядок важен. Сначала база: соединение должно быть живым до того, как
    # кто-нибудь в неё пойдёт, а UserMiddleware идёт туда первой же строкой.
    dispatcher.update.outer_middleware(DatabaseMiddleware())
    # Внешняя мидлварь: язык и пояс должны быть включены до того, как
    # хендлеры и фильтры начнут что-то показывать.
    dispatcher.update.outer_middleware(UserMiddleware())
    dispatcher.errors.register(errors.on_error)
    dispatcher.include_routers(*ROUTERS)
    return dispatcher


async def _poll(token):
    # parse_mode=None: всё пишем обычным текстом. С разметкой пришлось бы
    # экранировать имена и тексты учеников, а любая пропущенная скобка
    # превращается в ошибку отправки.
    bot = Bot(token=token, default=DefaultBotProperties(parse_mode=None))
    dispatcher = build_dispatcher()
    try:
        # Если у бота когда-то был вебхук, long polling с ним не заработает.
        await bot.delete_webhook(drop_pending_updates=False)
        # Работы, которые прошлый запуск не успел отправить.
        await resume_drafts(bot)
        await dispatcher.start_polling(bot, tasks_concurrency_limit=TASKS_AT_ONCE)
    finally:
        await bot.session.close()


async def _idle():
    """Ждать вечно. Так контейнер не уходит в перезапуск по кругу."""
    await asyncio.Event().wait()


def run():
    """Точка входа: её зовёт manage.py run_bot."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        logger.warning(
            "TELEGRAM_BOT_TOKEN пуст — бот не запущен. Возьмите токен у "
            "@BotFather, положите в .env и перезапустите сервис bot."
        )
        asyncio.run(_idle())
        return
    asyncio.run(_poll(token))
