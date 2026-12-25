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
from django.core.files.base import ContentFile, File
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

# Сколько пикселей готовы развернуть в память. Вес файла об этом не говорит:
# png со сторонами 30000×30000 занимает пару мегабайт, а распакованный — почти
# три гигабайта. Это «бомба сжатия», и защищаться от неё надо до распаковки:
# размер картинки лежит в заголовке, его и смотрим. 50 Мп с запасом покрывают
# любую телефонную камеру.
MAX_IMAGE_PIXELS = 50_000_000

# Jpeg умеет распаковываться сразу уменьшенным, а png и heic — нет: они
# разворачиваются в память целиком. Файл в 157 КБ занимал так полгигабайта, и
# три таких сообщения подряд роняли сайт на маленьком сервере. Поэтому порог у
# них ниже: 16 Мп — снимок любого экрана, 25 Мп — обычное фото с айфона.
MAX_PIXELS_BY_FORMAT = {"PNG": 16_000_000, "HEIF": 25_000_000}

# У Pillow есть такая же проверка со своим порогом. Переставляем его на наш,
# чтобы картинка не развернулась в обход — например, в чужом коде.
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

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
    # MPO — тот же jpg, внутрь которого телефон положил вторую картинку.
    ".jpg": {"JPEG", "MPO"},
    ".jpeg": {"JPEG", "MPO"},
    ".png": {"PNG"},
    ".heic": {"HEIF"},
    ".heif": {"HEIF"},
}

PDF_MAGIC = b"%PDF"

# Качество пережатого JPEG. 85 — обычный компромисс: на глаз не отличить,
# а вес падает в разы. Тетрадный лист с формулами читается спокойно.
JPEG_QUALITY = 85
SMALL_JPEG_QUALITY = 92

# Что из сопутствующих данных картинки сохраняем. Всё остальное выбрасываем.
KEPT_INFO = {"icc_profile", "transparency"}


@dataclass(frozen=True)
class PreparedFile:
    """Файл, готовый лечь в Attachment."""

    content: File
    original_name: str
    mime: str

    @property
    def size(self):
        return self.content.size


def _extension(name):
    return PurePosixPath(name or "").suffix.lower()


def _too_large(name, limit=MAX_IMAGE_PIXELS):
    """Ошибка про слишком крупную картинку. Текст один на обе проверки."""
    return ValidationError(
        _(
            "«%(name)s» слишком крупная: в ней больше %(limit)s Мп. "
            "Подойдёт обычный снимок с телефона."
        )
        % {"name": name, "limit": limit // 1_000_000},
        code="image_too_large",
    )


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
            # Image.open читает только заголовок: пиксели ещё не разворачиваются,
            # поэтому и формат, и размеры можно узнать безопасно.
            with Image.open(uploaded) as image:
                image_format = image.format
                width, height = image.size
        except Image.DecompressionBombError:
            # Совсем огромную картинку Pillow не открывает вовсе — у него свой
            # порог, вдвое выше нашего. Отвечаем то же, что и на своей проверке
            # ниже, иначе вместо понятного текста ученик получит 500.
            uploaded.seek(0)
            raise _too_large(uploaded.name)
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
        limit = MAX_PIXELS_BY_FORMAT.get(image_format, MAX_IMAGE_PIXELS)
        if width * height > limit:
            uploaded.seek(0)
            raise _too_large(uploaded.name, limit)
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


def display_name(name):
    """Имя, которое покажем человеку и поставим в заголовок при скачивании.

    Перевод строки в имени ломает заголовок Content-Disposition, и скачивание
    падает в 500. Каталоги отбрасываем заодно: «../../secret.jpg» — это
    «secret.jpg», в имени файла им делать нечего.
    """
    cleaned = PurePosixPath((name or "").replace("\\", "/")).name
    # isprintable() отсекает и перевод строки, и остальные управляющие символы,
    # но оставляет обычный пробел — «моя работа.jpg» пройдёт как есть.
    cleaned = "".join(char for char in cleaned if char.isprintable()).strip()
    return cleaned[:255] or "file"


def _storage_name(extension):
    """Имя файла на диске.

    Имя от пользователя на диск не кладём: там бывают и путь, и кириллица,
    и просто «IMG_0001.jpg» у половины учеников. Настоящее имя хранится
    в Attachment.original_name и показывается в интерфейсе.
    """
    return f"{get_random_string(20)}{extension}"


def _prepare_image(uploaded, extension):
    """Картинку — привести к нашему виду: jpg вместо heic, сторона до 2000px.

    Пересохраняем любую, даже маленькую: вместе со снимком телефон записывает
    место съёмки, а у тетради на столе это домашний адрес ученика.
    """
    uploaded.seek(0)
    with Image.open(uploaded) as image:
        is_heic = extension in (".heic", ".heif")
        too_big = max(image.size) > MAX_IMAGE_SIDE

        if too_big:
            # JPEG умеет распаковываться сразу уменьшенным — тогда полного
            # размера в памяти не бывает вовсе. Мельче, чем попросили, draft
            # не сделает, поэтому качество ужатия не страдает.
            image.draft(None, (MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            # Ужимаем до поворота: иначе в памяти лежат две полные копии.
            image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.LANCZOS)

        # Телефон часто пишет «снято боком» в EXIF, а не поворачивает пиксели.
        # Без этого фото тетради приезжает лежащим на боку.
        image = ImageOps.exif_transpose(image)
        # Координаты, модель телефона, комментарии. Оставляем только то, без
        # чего картинка выглядит иначе: цветовой профиль и прозрачность.
        image.info = {
            key: value for key, value in image.info.items() if key in KEPT_INFO
        }

        if is_heic:
            # JPEG не умеет ни прозрачность, ни палитру — приводим к RGB.
            image = image.convert("RGB")
            out_extension, out_format = ".jpg", "JPEG"
        else:
            out_extension = ".jpg" if extension in (".jpg", ".jpeg") else extension
            out_format = "JPEG" if out_extension == ".jpg" else "PNG"

        buffer = BytesIO()
        save_kwargs = {}
        if out_format == "JPEG":
            # Маленькую жмём бережнее: места она и так почти не занимает.
            quality = JPEG_QUALITY if too_big or is_heic else SMALL_JPEG_QUALITY
            save_kwargs = {"quality": quality, "optimize": True}
        image.save(buffer, format=out_format, **save_kwargs)

    return PreparedFile(
        content=ContentFile(buffer.getvalue(), name=_storage_name(out_extension)),
        original_name=_renamed(uploaded.name, out_extension),
        mime=ALLOWED_TYPES[out_extension],
    )


# В чём пересохраняем фото лендинга. Браузеры понимают только эти три формата.
SITE_PHOTO_FORMATS = {"JPEG": "JPEG", "MPO": "JPEG", "PNG": "PNG", "WEBP": "WEBP"}


def strip_photo(uploaded):
    """Фото для лендинга без места съёмки и прочих служебных данных.

    Размер не трогаем. Что не открылось или в другом формате — возвращаем как
    есть: решать, годится ли файл, — дело формы.
    """
    uploaded.seek(0)
    try:
        with Image.open(uploaded) as image:
            out_format = SITE_PHOTO_FORMATS.get(image.format)
            if out_format is None:
                return uploaded
            image = ImageOps.exif_transpose(image)
            image.info = {
                key: value for key, value in image.info.items() if key in KEPT_INFO
            }
            buffer = BytesIO()
            quality = {} if out_format == "PNG" else {"quality": SMALL_JPEG_QUALITY}
            image.save(buffer, format=out_format, **quality)
    except (OSError, ValueError, SyntaxError) as error:
        logger.warning("Фото %r не пересохранилось: %s", uploaded.name, error)
        raise unreadable(display_name(uploaded.name)) from error
    return ContentFile(buffer.getvalue(), name=uploaded.name)


def _renamed(original_name, extension):
    """Показать ученику имя с новым расширением: он отдавал heic, лежит jpg."""
    stem = PurePosixPath(display_name(original_name)).stem or "file"
    return f"{stem}{extension}"


def unreadable(name):
    """Ошибка про файл, который не дочитался. Текст один на все такие случаи."""
    return ValidationError(
        _(
            "«%(name)s» не удалось прочитать — похоже, файл передался не "
            "полностью. Пришлите его ещё раз."
        )
        % {"name": name},
        code="file_unreadable",
    )


def prepare_upload(uploaded):
    """Проверить файл и вернуть то, что кладём на диск.

    HEIC превращается в jpg, большая картинка ужимается до 2000px по длинной
    стороне, pdf уходит как есть.

    Целостность файла проверить заранее нельзя: validate_upload читает только
    заголовок и по нему судит о формате и размерах — так и надо, разворачивать
    в память что попало опасно. Но у оборванной закачки заголовок целый, а
    пиксели кончаются на середине, и узнаётся это здесь, при распаковке.
    Раньше отсюда наружу уходил OSError: в кабинете он превращался в 500, а
    в боте его молча съедал aiogram — ученик отправлял работу и не получал
    ни ответа, ни ошибки. Поэтому переводим его в обычный отказ формы.
    """
    extension = validate_upload(uploaded)
    try:
        if extension == ".pdf":
            uploaded.seek(0)
            return PreparedFile(
                # Обёртка, а не read(): десять pdf по 10 МБ не читаем в память.
                content=File(uploaded, name=_storage_name(extension)),
                original_name=display_name(uploaded.name),
                mime=ALLOWED_TYPES[extension],
            )
        return _prepare_image(uploaded, extension)
    except (OSError, ValueError, SyntaxError) as error:
        # UnidentifiedImageError тоже сюда: он наследник OSError. Остальными
        # двумя Pillow отвечает на испорченный png.
        logger.info("Файл %r не прочитался: %s", uploaded.name, error)
        raise unreadable(display_name(uploaded.name)) from error
