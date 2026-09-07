"""Несколько фото подряд — одно сообщение в ленте. §15 ТЗ.

Телеграм присылает альбом отдельными апдейтами, у которых совпадает
media_group_id. Если обрабатывать их как есть, ученик отправит пять листов
работы, а в ленте появится пять сообщений с одним файлом каждое.

Мидлварь копит апдейты одной группы и через секунду отдаёт хендлеру всю пачку
в data["album"]. Одиночное сообщение проходит насквозь, без задержки, — оно
тоже приходит альбомом из одного элемента, чтобы хендлер был один.
"""

import asyncio

from aiogram import BaseMiddleware

# Сколько ждать остальные части альбома. Секунда — обычный запас: телеграм
# шлёт их подряд, а лишняя секунда на отправку файлов незаметна.
COLLECT_DELAY = 1.0


class AlbumMiddleware(BaseMiddleware):
    """Собирает media group в список сообщений."""

    def __init__(self, delay=None):
        # None — брать COLLECT_DELAY в момент обработки. Так задержку можно
        # уменьшить в тестах, не пересобирая роутеры.
        self.delay = delay
        # Всё в одном цикле событий, поэтому обычного словаря достаточно:
        # переключение между корутинами происходит только на await.
        self.groups = {}

    async def __call__(self, handler, event, data):
        group_id = getattr(event, "media_group_id", None)
        if group_id is None:
            data["album"] = [event]
            return await handler(event, data)

        group = self.groups.setdefault(group_id, [])
        group.append(event)
        if len(group) > 1:
            # Пачку соберёт и обработает то сообщение, что пришло первым.
            return None

        await asyncio.sleep(COLLECT_DELAY if self.delay is None else self.delay)
        album = self.groups.pop(group_id, [event])
        album.sort(key=lambda message: message.message_id)
        data["album"] = album
        return await handler(event, data)
