"""Файлы из телеграма — в обычные загруженные файлы Django.

Дальше они уходят в services.save_attachments, тот же, что и у формы в
кабинете: и лимиты (10 МБ, 10 файлов, jpg/png/heic/pdf), и превращение heic
в jpg должны быть одни на сайт и на бота (§13 ТЗ). Здесь только скачивание.
"""

import logging
from dataclasses import dataclass

from django.core.files.uploadedfile import SimpleUploadedFile

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Downloaded:
    """Что удалось забрать из пачки сообщений."""

    files: list
    # True, если в сообщении было что-то, чего мы не умеем принимать:
    # видео, кружок, голосовое. Хендлер об этом предупредит.
    has_unsupported: bool


def _pick(message):
    """Что скачивать из сообщения: (file_id, имя файла) или None.

    У фотографии имени нет — телеграм отдаёт её как jpeg, поэтому имя
    придумываем сами. Размеров у фото несколько, берём самый большой:
    на нём видно, что написано в тетради.
    """
    if message.photo:
        largest = message.photo[-1]
        return largest.file_id, f"photo_{largest.file_unique_id}.jpg"
    if message.document:
        return message.document.file_id, message.document.file_name or "file"
    return None


def _has_other_media(message):
    return any(
        getattr(message, field, None)
        for field in ("video", "audio", "voice", "video_note", "animation", "sticker")
    )


async def download(bot, messages):
    """Скачать вложения всех сообщений пачки."""
    files = []
    has_unsupported = False
    for message in messages:
        picked = _pick(message)
        if picked is None:
            has_unsupported = has_unsupported or _has_other_media(message)
            continue
        file_id, name = picked
        buffer = await bot.download(file_id)
        files.append(SimpleUploadedFile(name, buffer.read()))
    return Downloaded(files=files, has_unsupported=has_unsupported)


def texts_of(messages):
    """Текст пачки: подписи и обычный текст, по одной строке на сообщение."""
    parts = [(message.text or message.caption or "").strip() for message in messages]
    return "\n".join(part for part in parts if part)
