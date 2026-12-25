"""Заглушка телеграма для тестов бота.

Подменяем не хендлеры, а границу с телеграмом: наружу уходят настоящие
объекты aiogram, апдейты идут через настоящий диспетчер со всеми роутерами,
фильтрами и мидлварями. Перехватываем только два места — вызов метода API
и скачивание файла. Так тест проверяет ровно то, что будет в бою: и порядок
роутеров, и сборку альбома, и включение пояса.
"""

import atexit
from datetime import datetime, timezone as dt_timezone
from io import BytesIO
from itertools import count

from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import GetFile, SendMessage
from aiogram.types import (
    CallbackQuery,
    Chat,
    Document,
    Message,
    PhotoSize,
    Sticker,
    Update,
    User as TelegramUser,
    Video,
)

from bot.flood import FloodMiddleware
from bot.main import build_dispatcher

# Токен ненастоящий, но по форме правильный: aiogram проверяет её при создании.
TEST_TOKEN = "42:TESTTESTTESTTESTTESTTESTTESTTESTTES"

_ids = count(1)
_dispatcher = None


def shared_dispatcher():
    """Диспетчер один на весь прогон, но с чистой памятью состояний.

    Роутеры в aiogram — объекты модуля, и присоединить их можно только к
    одному диспетчеру: второй build_dispatcher() падает. Поэтому диспетчер
    собирается один раз, а хранилище шагов (выбор домашки, отзыв) меняется
    на пустое перед каждым тестом — иначе состояние протечёт в соседний.
    """
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = build_dispatcher()
        # aiogram держит в кеше последние 128 апдейтов. Дожив до выхода из
        # Python, их даты иногда роняют pydantic_core (Segmentation fault):
        # тесты зелёные, а код возврата — ошибка. Поэтому чистим перед выходом.
        atexit.register(Update.event_type.fget.cache_clear)
    _dispatcher.fsm.storage = MemoryStorage()
    for middleware in _dispatcher.update.outer_middleware:
        if isinstance(middleware, FloodMiddleware):
            # Иначе сотня тестов подряд сошла бы за поток от одного чата.
            middleware.recent.clear()
    return _dispatcher


class FakeBot(Bot):
    """Бот, который никуда не ходит: складывает вызовы в список."""

    def __init__(self, files=None, broken=()):
        super().__init__(token=TEST_TOKEN)
        self.calls = []
        # file_id → содержимое файла, которое «отдаст» телеграм.
        self.files = files or {}
        # file_id, на которых скачивание падает: моргнула сеть, файл протух.
        self.broken = set(broken)

    async def __call__(self, method, request_timeout=None):
        self.calls.append(method)
        if isinstance(method, SendMessage):
            return make_message(text=method.text, chat_id=method.chat_id)
        return True

    async def download(self, file, destination=None, **kwargs):
        file_id = getattr(file, "file_id", file)
        if file_id in self.broken:
            raise TelegramNetworkError(
                method=GetFile(file_id=file_id), message="сеть отвалилась"
            )
        return BytesIO(self.files[file_id])

    # --- что тест обычно спрашивает --------------------------------------

    @property
    def texts(self):
        """Тексты отправленных сообщений по порядку."""
        return [call.text for call in self.calls if isinstance(call, SendMessage)]

    @property
    def last_text(self):
        return self.texts[-1] if self.texts else ""

    def texts_to(self, chat_id):
        return [
            call.text
            for call in self.calls
            if isinstance(call, SendMessage) and call.chat_id == chat_id
        ]


def make_photo(file_id="photo-1"):
    return PhotoSize(
        file_id=file_id, file_unique_id=file_id, width=800, height=600, file_size=1000
    )


def make_document(
    file_id="doc-1",
    file_name="task.pdf",
    mime_type="application/pdf",
    file_size=None,
):
    """Документ. file_size телеграм присылает вместе с апдейтом, до скачивания."""
    return Document(
        file_id=file_id,
        file_unique_id=file_id,
        file_name=file_name,
        mime_type=mime_type,
        file_size=file_size,
    )


def make_sticker(file_id="sticker-1"):
    return Sticker(
        file_id=file_id,
        file_unique_id=file_id,
        type="regular",
        width=512,
        height=512,
        is_animated=False,
        is_video=False,
    )


def make_video(file_id="video-1"):
    return Video(
        file_id=file_id,
        file_unique_id=file_id,
        width=640,
        height=480,
        duration=5,
    )


def make_message(
    text=None,
    chat_id=100,
    telegram_id=100,
    photo=None,
    document=None,
    video=None,
    sticker=None,
    caption=None,
    media_group_id=None,
    reply_to_message=None,
):
    """Входящее сообщение. chat_id по умолчанию совпадает с id пользователя."""
    return Message(
        message_id=next(_ids),
        date=datetime.now(tz=dt_timezone.utc),
        chat=Chat(id=chat_id, type="private"),
        from_user=TelegramUser(
            id=telegram_id, is_bot=False, first_name="Аня", username="anya"
        ),
        text=text,
        caption=caption,
        photo=[photo] if photo else None,
        document=document,
        video=video,
        sticker=sticker,
        media_group_id=media_group_id,
        reply_to_message=reply_to_message,
    )


def message_update(**kwargs):
    return Update(update_id=next(_ids), message=make_message(**kwargs))


def callback_update(data, telegram_id=100, chat_id=100):
    """Нажатие на инлайн-кнопку под сообщением бота."""
    return Update(
        update_id=next(_ids),
        callback_query=CallbackQuery(
            id=str(next(_ids)),
            chat_instance="1",
            data=data,
            from_user=TelegramUser(
                id=telegram_id, is_bot=False, first_name="Аня", username="anya"
            ),
            message=make_message(text="кнопки", chat_id=chat_id),
        ),
    )
