"""Файлы из телеграма — в обычные загруженные файлы Django.

Дальше они уходят в services.save_attachments, тот же, что и у формы в
кабинете: и лимиты (10 МБ, 10 файлов, jpg/png/heic/pdf), и превращение heic
в jpg должны быть одни на сайт и на бота (§13 ТЗ). Здесь только скачивание.
"""

import logging
from dataclasses import dataclass, field

from aiogram.exceptions import TelegramAPIError
from django.core.files.uploadedfile import SimpleUploadedFile

from core import files as files_module

logger = logging.getLogger(__name__)

# Сколько байт бот готов держать в памяти за одну пачку. Скачанный файл лежит
# в памяти целиком, а в альбоме их бывает десять: по 10 МБ каждый — и процесс
# бота падает по памяти. Поэтому пачка целиком ограничена отдельно от файла.
MAX_ALBUM_SIZE = 3 * files_module.MAX_FILE_SIZE


@dataclass(frozen=True)
class Downloaded:
    """Что удалось забрать из пачки сообщений."""

    files: list
    # True, если в сообщении было что-то, чего мы не умеем принимать:
    # видео, кружок, голосовое. Хендлер об этом предупредит.
    has_unsupported: bool
    # Имена файлов, которые мы не стали скачивать: слишком тяжёлые.
    too_big: list = field(default_factory=list)
    # Имена файлов, которые телеграм не отдал: моргнула сеть или файл у него
    # уже протух. Промолчать нельзя — отправитель уверен, что работа ушла.
    failed: list = field(default_factory=list)


def _pick(message):
    """Что скачивать: (file_id, имя, размер по метаданным) или None.

    У фотографии имени нет — телеграм отдаёт её как jpeg, поэтому имя
    придумываем сами. Размеров у фото несколько, берём самый большой:
    на нём видно, что написано в тетради.

    Размер телеграм присылает вместе с апдейтом, ещё до скачивания; иногда
    его нет — тогда None, и вес выяснится только по факту.
    """
    if message.photo:
        largest = message.photo[-1]
        return (
            largest.file_id,
            f"photo_{largest.file_unique_id}.jpg",
            largest.file_size,
        )
    if message.document:
        return (
            message.document.file_id,
            files_module.display_name(message.document.file_name),
            message.document.file_size,
        )
    return None


def sizes_of(messages):
    """Вес файлов пачки, которые мы станем скачивать. Для лимита до скачивания."""
    picked = [_pick(message) for message in messages]
    sizes = [item[2] or 0 for item in picked if item is not None]
    return [size for size in sizes if size <= files_module.MAX_FILE_SIZE]


def _has_other_media(message):
    return any(
        getattr(message, kind, None)
        for kind in ("video", "audio", "voice", "video_note", "animation", "sticker")
    )


async def download(bot, messages):
    """Скачать вложения всех сообщений пачки, не выходя за лимиты по памяти.

    Вес каждого файла и вес всей пачки проверяются по метаданным апдейта,
    до скачивания: bot.download() читает файл в память целиком, а телеграм
    отдаёт документы весом до двух гигабайт. Что не влезло — не качаем,
    имена возвращаем хендлеру, он о них скажет.

    Сбой скачивания не роняет всю пачку: остальные файлы доезжают, а имя
    непрочитанного возвращается отдельным списком. Раньше исключение отсюда
    доходило до aiogram, тот его записывал в лог, и на этом всё кончалось —
    человек в чате не получал вообще ничего.
    """
    files = []
    has_unsupported = False
    too_big = []
    failed = []
    left = MAX_ALBUM_SIZE
    for message in messages:
        picked = _pick(message)
        if picked is None:
            has_unsupported = has_unsupported or _has_other_media(message)
            continue
        file_id, name, size = picked
        limit = min(files_module.MAX_FILE_SIZE, left)
        if size is not None and size > limit:
            too_big.append(name)
            continue

        try:
            buffer = await bot.download(file_id)
            content = buffer.read()
        except (TelegramAPIError, OSError) as error:
            # TelegramAPIError — отказ телеграма, OSError — оборванная сеть
            # и таймаут (asyncio.TimeoutError это тот же TimeoutError).
            logger.warning("Не скачался файл %s (%s): %s", name, file_id, error)
            failed.append(name)
            continue

        # Размера в апдейте могло и не быть — тогда сверяем уже по факту.
        if len(content) > limit:
            too_big.append(name)
            continue

        left -= len(content)
        files.append(SimpleUploadedFile(name, content))
    return Downloaded(
        files=files,
        has_unsupported=has_unsupported,
        too_big=too_big,
        failed=failed,
    )


def texts_of(messages):
    """Текст пачки: подписи и обычный текст, по одной строке на сообщение."""
    parts = [(message.text or message.caption or "").strip() for message in messages]
    return "\n".join(part for part in parts if part)
