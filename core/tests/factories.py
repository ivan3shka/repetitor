"""Мелкие помощники, чтобы тесты не повторяли одно и то же."""

from datetime import time, timedelta
from io import BytesIO
from zlib import crc32

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from core.choices import (
    AvailabilityMode,
    Duration,
    ExceptionType,
    Mode,
    RequestKind,
    RequestStatus,
    Role,
    Weekday,
)
from core.models import (
    Availability,
    AvailabilityException,
    Homework,
    Lesson,
    LessonSeries,
    RescheduleRequest,
    StudentProfile,
    User,
)

PASSWORD = "test-pass-12345"


def make_tutor(email="tutor@test.local", **kwargs):
    return User.objects.create_user(
        email=email,
        password=PASSWORD,
        full_name=kwargs.pop("full_name", "Алексей Демидов"),
        role=Role.TUTOR,
        **kwargs,
    )


def make_student(email="student@test.local", with_profile=True, **kwargs):
    student = User.objects.create_user(
        email=email,
        password=PASSWORD,
        full_name=kwargs.pop("full_name", "Анна Соколова"),
        role=Role.STUDENT,
        **kwargs,
    )
    # Профиль ученику заводит сигнал на post_save, создавать его тут больше
    # не надо. with_profile=False — это про базу, заведённую до появления
    # сигнала: сносим профиль явно, чтобы такую ситуацию можно было
    # воспроизвести в тесте.
    if not with_profile:
        StudentProfile.objects.filter(user=student).delete()
    return student


def make_series(student, **kwargs):
    return LessonSeries.objects.create(
        student=student,
        weekday=kwargs.pop("weekday", Weekday.TUESDAY),
        time_local=kwargs.pop("time_local", timezone.now().time().replace(microsecond=0)),
        duration_minutes=kwargs.pop("duration_minutes", Duration.SHORT),
        mode=kwargs.pop("mode", Mode.ONLINE),
        active_from=kwargs.pop("active_from", timezone.now().date()),
        **kwargs,
    )


def make_lesson(student, **kwargs):
    return Lesson.objects.create(
        student=student,
        starts_at_utc=kwargs.pop("starts_at_utc", timezone.now() + timedelta(days=3)),
        **kwargs,
    )


def make_availability(**kwargs):
    """Окно доступности репетитора. Время — в его поясе, не в поясе ученика."""
    return Availability.objects.create(
        weekday=kwargs.pop("weekday", Weekday.TUESDAY),
        time_from=kwargs.pop("time_from", time(10, 0)),
        time_to=kwargs.pop("time_to", time(12, 0)),
        mode=kwargs.pop("mode", AvailabilityMode.ANY),
        **kwargs,
    )


def make_exception(day, **kwargs):
    """Исключение в доступности на конкретную дату."""
    return AvailabilityException.objects.create(
        date=day,
        type=kwargs.pop("type", ExceptionType.CLOSED),
        mode=kwargs.pop("mode", AvailabilityMode.ANY),
        **kwargs,
    )


def make_hold(lesson, requested_starts_at_utc, **kwargs):
    """Запрос на перенос, удерживающий слот."""
    return RescheduleRequest.objects.create(
        lesson=lesson,
        kind=RequestKind.MOVE,
        requested_starts_at_utc=requested_starts_at_utc,
        status=kwargs.pop("status", RequestStatus.PENDING),
        hold_until=kwargs.pop("hold_until", timezone.now() + timedelta(hours=48)),
        **kwargs,
    )


# --- Файлы для тестов загрузки ----------------------------------------------


def make_image_bytes(image_format="JPEG", size=(200, 150), color=(200, 40, 40)):
    """Настоящая картинка в байтах: тесты грузят их как обычные файлы."""
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format=image_format)
    return buffer.getvalue()


def make_photo_with_gps(image_format="JPEG", size=(300, 200), orientation=1):
    """Снимок, как с телефона: место съёмки, поворот и текстовая приписка."""
    exif = Image.Exif()
    exif[0x0112] = orientation
    exif[0x010E] = "secret-place"  # описание снимка
    exif.get_ifd(0x8825).update({1: "S", 2: (34.0, 36.0, 12.0)})  # широта
    extra = {"exif": exif}
    if image_format == "PNG":
        extra["pnginfo"] = PngInfo()
        extra["pnginfo"].add_text("Comment", "secret-place")
    elif image_format == "JPEG":
        extra["comment"] = b"secret-place"
        extra["xmp"] = b"<x>secret-place</x>"
    buffer = BytesIO()
    Image.new("RGB", size, "white").save(buffer, format=image_format, **extra)
    return buffer.getvalue()


def make_png_declaring_size(width, height):
    """Маленький png, который в заголовке объявляет картинку любого размера.

    Так выглядит «бомба сжатия»: файл на пару килобайт, а распакованный —
    гигабайты. Настоящую такую картинку в тесте не сделать, да и не нужно:
    проверка размеров смотрит именно в заголовок. Правим ширину и высоту
    в IHDR и пересчитываем его контрольную сумму, иначе Pillow не откроет.
    """
    raw = bytearray(make_image_bytes("PNG", (10, 10)))
    raw[16:24] = width.to_bytes(4, "big") + height.to_bytes(4, "big")
    raw[29:33] = crc32(bytes(raw[12:29])).to_bytes(4, "big")
    return bytes(raw)


def make_jpeg_declaring_size(width, height):
    """То же для jpeg: размеры лежат в блоке SOF0, сразу после его длины."""
    raw = bytearray(make_image_bytes("JPEG", (10, 10)))
    start = raw.index(b"\xff\xc0") + 5
    raw[start : start + 4] = height.to_bytes(2, "big") + width.to_bytes(2, "big")
    return bytes(raw)


def make_upload(name="photo.jpg", image_format="JPEG", size=(200, 150)):
    """Загруженный файл-картинка."""
    content = make_image_bytes(image_format, size)
    return SimpleUploadedFile(name, content, content_type="image/jpeg")


def make_truncated_upload(name="photo.jpg", size=(2400, 1800)):
    """Недокачанная фотография: заголовок целый, пиксели кончаются на середине.

    Так приезжает снимок с телефона на плохой связи. Проверка по заголовку
    такой файл пропускает — формат и размеры в нём на месте; ломается только
    распаковка.
    """
    content = make_image_bytes("JPEG", size)
    return SimpleUploadedFile(
        name, content[: len(content) // 2], content_type="image/jpeg"
    )


def make_pdf_upload(name="task.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4 \n1 0 obj\n", content_type="application/pdf")


def make_homework(student, **kwargs):
    lesson = kwargs.pop("lesson", None) or make_lesson(student)
    return Homework.objects.create(
        lesson=lesson,
        text=kwargs.pop("text", "Параграф 12, задачи 4–9"),
        due_at_utc=kwargs.pop("due_at_utc", timezone.now() + timedelta(days=2)),
        **kwargs,
    )
