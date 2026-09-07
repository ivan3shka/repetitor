"""Приём загруженных файлов: что пускаем и во что превращаем. §13 ТЗ.

Здесь только механика формата: размер, тип, конвертация, ужатие. Кто кому
и куда прикрепляет файл — в services.py. Модуль зовут и форма кабинета,
и (потом) бот, поэтому он ничего не знает ни про request, ни про модели.
"""

import logging
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils.crypto import get_random_string
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

logger = logging.getLogger(__name__)

# Снимки с айфона приходят в HEIC. Pillow сам такой файл не откроет: это
# HEVC внутри контейнера HEIF, декодера в нём нет. pillow_heif доучивает
# Pillow этому формату, дальше работает обычный Image.open().
register_heif_opener()

# Числа из §13 ТЗ. Это правило, а не конфигурация, поэтому здесь, не в .env.
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 МБ на файл
MAX_FILES = 10  # за одну отправку
MAX_IMAGE_SIDE = 2000  # длинная сторона картинки после ужатия

# Расширение → MIME. Всё, чего в этом списке нет, не принимаем.
ALLOWED_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".heic": "image/heic",
    ".heif": "image/heic",
    ".pdf": "application/pdf",
}

# Что Pillow должен увидеть внутри файла с таким расширением. Расширению
# верить нельзя: переименовать .exe в .jpg умеет кто угодно.
EXPECTED_FORMATS = {
    ".jpg": {"JPEG"},
    ".jpeg": {"JPEG"},
    ".png": {"PNG"},
    ".heic": {"HEIF"},
    ".heif": {"HEIF"},
}

PDF_MAGIC = b"%PDF"

# Качество пережатого JPEG. 85 — обычный компромисс: на глаз не отличить,
# а вес падает в разы. Тетрадный лист с формулами читается спокойно.
JPEG_QUALITY = 85


@dataclass(frozen=True)
class PreparedFile:
    """Файл, готовый лечь в Attachment."""

    content: ContentFile
    original_name: str
    mime: str

    @property
    def size(self):
        return self.content.size


def _extension(name):
    return PurePosixPath(name or "").suffix.lower()


def validate_upload(uploaded):
    """Проверить один файл. Не подходит — ValidationError с внятным текстом."""
    if uploaded.size > MAX_FILE_SIZE:
        raise ValidationError(
            _(
                "«%(name)s» весит %(size)s МБ, а можно не больше %(limit)s МБ. "
                "Сфотографируйте помельче или пришлите файлы по одному."
            )
            % {
                "name": uploaded.name,
                "size": round(uploaded.size / 1024 / 1024, 1),
                "limit": MAX_FILE_SIZE // 1024 // 1024,
            },
            code="file_too_big",
        )

    extension = _extension(uploaded.name)
    if extension not in ALLOWED_TYPES:
        raise ValidationError(
            _("«%(name)s» такого типа мы не принимаем. Подойдут jpg, png, heic и pdf.")
            % {"name": uploaded.name},
            code="file_type_not_allowed",
        )

    # Смотрим внутрь файла, а не только на имя.
    uploaded.seek(0)
    if extension == ".pdf":
        if uploaded.read(len(PDF_MAGIC)) != PDF_MAGIC:
            uploaded.seek(0)
            raise ValidationError(
                _("«%(name)s» только называется pdf, а внутри что-то другое.")
                % {"name": uploaded.name},
                code="file_broken",
            )
    else:
        try:
            with Image.open(uploaded) as image:
                image_format = image.format
        except (UnidentifiedImageError, OSError, ValueError):
            uploaded.seek(0)
            raise ValidationError(
                _("«%(name)s» не открывается как картинка. Попробуйте пересохранить.")
                % {"name": uploaded.name},
                code="file_broken",
            )
        if image_format not in EXPECTED_FORMATS[extension]:
            uploaded.seek(0)
            raise ValidationError(
                _("«%(name)s» только называется картинкой, а внутри что-то другое.")
                % {"name": uploaded.name},
                code="file_broken",
            )
    uploaded.seek(0)
    return extension


def validate_uploads(files):
    """Проверить пачку файлов целиком: и количество, и каждый по отдельности."""
    files = list(files)
    if len(files) > MAX_FILES:
        raise ValidationError(
            ngettext(
                "За раз можно приложить %(limit)d файл, а выбрано %(count)d.",
                "За раз можно приложить %(limit)d файлов, а выбрано %(count)d.",
                MAX_FILES,
            )
            % {"limit": MAX_FILES, "count": len(files)},
            code="too_many_files",
        )
    for uploaded in files:
        validate_upload(uploaded)
    return files


def _storage_name(extension):
    """Имя файла на диске.

    Имя от пользователя на диск не кладём: там бывают и путь, и кириллица,
    и просто «IMG_0001.jpg» у половины учеников. Настоящее имя хранится
    в Attachment.original_name и показывается в интерфейсе.
    """
    return f"{get_random_string(20)}{extension}"


def _prepare_image(uploaded, extension):
    """Картинку — привести к нашему виду: jpg вместо heic, сторона до 2000px.

    jpg и png, которые и так помещаются в 2000px, пересохранять не будем:
    лишнее пережатие только портит качество и ничего не экономит.
    """
    uploaded.seek(0)
    with Image.open(uploaded) as image:
        # Телефон часто пишет «снято боком» в EXIF, а не поворачивает пиксели.
        # Без этого фото тетради приезжает лежащим на боку.
        image = ImageOps.exif_transpose(image)
        is_heic = extension in (".heic", ".heif")
        too_big = max(image.size) > MAX_IMAGE_SIDE

        if not is_heic and not too_big:
            uploaded.seek(0)
            return PreparedFile(
                content=ContentFile(uploaded.read(), name=_storage_name(extension)),
                original_name=uploaded.name,
                mime=ALLOWED_TYPES[extension],
            )

        if too_big:
            image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.LANCZOS)

        if is_heic:
            # JPEG не умеет ни прозрачность, ни палитру — приводим к RGB.
            image = image.convert("RGB")
            out_extension, out_format = ".jpg", "JPEG"
        else:
            out_extension = ".jpg" if extension in (".jpg", ".jpeg") else extension
            out_format = "JPEG" if out_extension == ".jpg" else "PNG"

        buffer = BytesIO()
        save_kwargs = (
            {"quality": JPEG_QUALITY, "optimize": True} if out_format == "JPEG" else {}
        )
        image.save(buffer, format=out_format, **save_kwargs)

    return PreparedFile(
        content=ContentFile(buffer.getvalue(), name=_storage_name(out_extension)),
        original_name=_renamed(uploaded.name, out_extension),
        mime=ALLOWED_TYPES[out_extension],
    )


def _renamed(original_name, extension):
    """Показать ученику имя с новым расширением: он отдавал heic, лежит jpg."""
    stem = PurePosixPath(original_name or "file").stem or "file"
    return f"{stem}{extension}"


def prepare_upload(uploaded):
    """Проверить файл и вернуть то, что кладём на диск.

    HEIC превращается в jpg, большая картинка ужимается до 2000px по длинной
    стороне, pdf уходит как есть.
    """
    extension = validate_upload(uploaded)
    if extension == ".pdf":
        uploaded.seek(0)
        return PreparedFile(
            content=ContentFile(uploaded.read(), name=_storage_name(extension)),
            original_name=uploaded.name,
            mime=ALLOWED_TYPES[extension],
        )
    return _prepare_image(uploaded, extension)
