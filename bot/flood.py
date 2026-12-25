"""Защита от потока сообщений: один чат не должен занимать бота за всех.

Человек столько не пишет: шестьдесят апдейтов в минуту — это альбом за альбомом
без остановки. Лишнее молча пропускаем: отвечать на поток — тоже работа.
"""

import logging
import time
from collections import deque

from aiogram import BaseMiddleware

logger = logging.getLogger(__name__)

LIMIT = 60
WINDOW = 60.0


class FloodMiddleware(BaseMiddleware):
    """Стоит первой: лишний апдейт не должен дойти даже до базы."""

    def __init__(self):
        # Чат → когда от него приходили апдейты. Память процесса: перезапуск
        # счётчик обнулит, и ничего страшного в этом нет.
        self.recent = {}

    async def __call__(self, handler, event, data):
        sender = data.get("event_from_user")
        if sender is None or self._allow(sender.id):
            return await handler(event, data)
        return None

    def _allow(self, sender_id, now=None):
        now = time.monotonic() if now is None else now
        if len(self.recent) > 1000:
            # Чаты, которые давно молчат, из памяти выбрасываем.
            self.recent = {
                key: times for key, times in self.recent.items()
                if times and now - times[-1] < WINDOW
            }
        times = self.recent.setdefault(sender_id, deque())
        while times and now - times[0] >= WINDOW:
            times.popleft()
        if len(times) >= LIMIT:
            return False
        times.append(now)
        if len(times) == LIMIT:
            logger.warning("Чат %s шлёт слишком много, лишнее пропускаем", sender_id)
        return True
