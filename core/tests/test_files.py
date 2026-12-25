"""Приём файлов: что пускаем, во что превращаем. §13 ТЗ."""

import warnings
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from core import files
from core.tests.base import TestCase
from core.tests.factories import (
    make_image_bytes,
    make_pdf_upload,
    make_photo_with_gps,
    make_jpeg_declaring_size,
    make_png_declaring_size,
    make_truncated_upload,
    make_upload,
)


def open_prepared(prepared):
    """Открыть подготовленный файл картинкой — чтобы посмотреть формат и размер."""
    prepared.content.seek(0)
    return Image.open(BytesIO(prepared.content.read()))


def gps_of(image):
    """Координаты съёмки из файла. Пустой словарь — их там нет."""
    return dict(image.getexif().get_ifd(0x8825))


class SizeAndCountTests(TestCase):
    def test_too_big_file_is_rejected(self):
        big = SimpleUploadedFile(
            "huge.jpg", b"\xff\xd8" + b"0" * files.MAX_FILE_SIZE, "image/jpeg"
        )
        with self.assertRaises(ValidationError) as caught:
            files.validate_upload(big)
        self.assertEqual(caught.exception.code, "file_too_big")

    def test_file_at_the_limit_passes(self):
        """Ровно 10 МБ — ещё можно: граница включительная."""
        content = make_image_bytes()
        padded = content + b"\x00" * (files.MAX_FILE_SIZE - len(content))
        upload = SimpleUploadedFile("edge.jpg", padded, "image/jpeg")
        self.assertEqual(upload.size, files.MAX_FILE_SIZE)
        self.assertEqual(files.validate_upload(upload), ".jpg")

    def test_eleventh_file_is_rejected(self):
        uploads = [make_upload(f"page{i}.jpg") for i in range(files.MAX_FILES + 1)]
        with self.assertRaises(ValidationError) as caught:
            files.validate_uploads(uploads)
        self.assertEqual(caught.exception.code, "too_many_files")

    def test_ten_files_pass(self):
        uploads = [make_upload(f"page{i}.jpg") for i in range(files.MAX_FILES)]
        self.assertEqual(len(files.validate_uploads(uploads)), files.MAX_FILES)


class TypeTests(TestCase):
    def test_unknown_extension_is_rejected(self):
        upload = SimpleUploadedFile("virus.exe", b"MZ\x90\x00", "application/x-msdownload")
        with self.assertRaises(ValidationError) as caught:
            files.validate_upload(upload)
        self.assertEqual(caught.exception.code, "file_type_not_allowed")

    def test_renamed_file_is_rejected(self):
        """Расширению не верим: смотрим, что внутри."""
        upload = SimpleUploadedFile("virus.jpg", b"MZ\x90\x00 not an image", "image/jpeg")
        with self.assertRaises(ValidationError) as caught:
            files.validate_upload(upload)
        self.assertEqual(caught.exception.code, "file_broken")

    def test_png_named_jpg_is_rejected(self):
        upload = SimpleUploadedFile("sneaky.jpg", make_image_bytes("PNG"), "image/jpeg")
        with self.assertRaises(ValidationError) as caught:
            files.validate_upload(upload)
        self.assertEqual(caught.exception.code, "file_broken")

    def test_pdf_passes_as_is(self):
        prepared = files.prepare_upload(make_pdf_upload())
        self.assertEqual(prepared.mime, "application/pdf")
        self.assertEqual(prepared.original_name, "task.pdf")
        prepared.content.seek(0)
        self.assertTrue(prepared.content.read().startswith(b"%PDF"))

    def test_fake_pdf_is_rejected(self):
        upload = SimpleUploadedFile("fake.pdf", b"just text", "application/pdf")
        with self.assertRaises(ValidationError) as caught:
            files.validate_upload(upload)
        self.assertEqual(caught.exception.code, "file_broken")


class ImageProcessingTests(TestCase):
    def test_heic_is_converted_to_jpg(self):
        upload = SimpleUploadedFile(
            "IMG_0042.heic", make_image_bytes("HEIF", (800, 600)), "image/heic"
        )
        prepared = files.prepare_upload(upload)

        self.assertEqual(prepared.mime, "image/jpeg")
        self.assertEqual(prepared.original_name, "IMG_0042.jpg")
        self.assertEqual(open_prepared(prepared).format, "JPEG")

    def test_heic_is_converted_and_shrunk_at_once(self):
        upload = SimpleUploadedFile(
            "IMG_0043.heic", make_image_bytes("HEIF", (4032, 3024)), "image/heic"
        )
        prepared = files.prepare_upload(upload)

        image = open_prepared(prepared)
        self.assertEqual(image.format, "JPEG")
        self.assertEqual(max(image.size), files.MAX_IMAGE_SIDE)

    def test_long_side_is_shrunk_to_2000(self):
        upload = SimpleUploadedFile(
            "big.jpg", make_image_bytes("JPEG", (4000, 1000)), "image/jpeg"
        )
        prepared = files.prepare_upload(upload)

        image = open_prepared(prepared)
        self.assertEqual(image.size, (2000, 500))  # пропорции сохранены

    def test_small_image_keeps_its_size_and_format(self):
        upload = SimpleUploadedFile(
            "small.png", make_image_bytes("PNG", (300, 200)), "image/png"
        )
        prepared = files.prepare_upload(upload)

        image = open_prepared(prepared)
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (300, 200))
        self.assertEqual(image.getpixel((5, 5)), (200, 40, 40))
        self.assertEqual(prepared.mime, "image/png")

    def test_photo_loses_the_place_where_it_was_taken(self):
        """Координаты съёмки — это домашний адрес ученика. Стираем у любых фото."""
        for size in ((300, 200), (2400, 1800)):
            for image_format, name in (("JPEG", "a.jpg"), ("PNG", "a.png")):
                with self.subTest(size=size, image_format=image_format):
                    content = make_photo_with_gps(image_format, size)
                    # Проверяем саму проверку: в исходнике всё это есть.
                    self.assertIn(b"secret-place", content)
                    self.assertTrue(gps_of(Image.open(BytesIO(content))))

                    prepared = files.prepare_upload(SimpleUploadedFile(name, content))

                    prepared.content.seek(0)
                    raw = prepared.content.read()
                    self.assertNotIn(b"secret-place", raw)
                    self.assertNotIn(b"Exif", raw)
                    self.assertFalse(gps_of(Image.open(BytesIO(raw))))

    def test_small_photo_taken_sideways_is_turned(self):
        """Вместе с меткой «снято боком» стёрся бы и поворот — делаем его сами."""
        content = make_photo_with_gps("JPEG", (300, 200), orientation=6)
        prepared = files.prepare_upload(SimpleUploadedFile("side.jpg", content))
        self.assertEqual(open_prepared(prepared).size, (200, 300))

    def test_photo_with_a_second_picture_inside_is_accepted(self):
        """Часть телефонов пишет jpg с двумя кадрами, для Pillow это MPO."""
        frame = Image.new("RGB", (80, 60), "red")
        buffer = BytesIO()
        frame.save(buffer, "MPO", save_all=True, append_images=[frame.copy()])
        prepared = files.prepare_upload(
            SimpleUploadedFile("phone.jpg", buffer.getvalue())
        )
        self.assertEqual(open_prepared(prepared).format, "JPEG")

    def test_site_photo_is_cleaned_too(self):
        """Фото лендинга скачает кто угодно."""
        for image_format in ("JPEG", "PNG", "WEBP"):
            with self.subTest(image_format=image_format):
                content = make_photo_with_gps(image_format, (300, 200))
                cleaned = files.strip_photo(SimpleUploadedFile("me.img", content))
                image = Image.open(cleaned)
                self.assertEqual(image.format, image_format)
                self.assertFalse(gps_of(image))

    def test_stored_name_is_not_taken_from_the_user(self):
        """На диск кладём случайное имя, настоящее храним отдельно."""
        upload = make_upload("../../../etc/passwd.jpg")
        prepared = files.prepare_upload(upload)
        self.assertNotIn("passwd", prepared.content.name)
        self.assertTrue(prepared.content.name.endswith(".jpg"))


class PixelBombTests(TestCase):
    """Вес файла ничего не говорит о том, во что он развернётся. §13 ТЗ.

    Картинки в этих тестах ненастоящие: в заголовке они объявляют размер,
    которого в файле нет. Так и работает бомба — и так же её ловим, не
    распаковывая: до пикселей дело не доходит.
    """

    def check_rejected(self, width, height):
        content = make_png_declaring_size(width, height)
        self.assertLess(len(content), files.MAX_FILE_SIZE)  # по весу прошла бы

        upload = SimpleUploadedFile("bomb.png", content, "image/png")
        # Pillow на такую картинку ещё и ругается в stderr. Ругань ожидаемая,
        # в выводе тестов она только мешает.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with self.assertRaises(ValidationError) as caught:
                files.validate_upload(upload)
        self.assertEqual(caught.exception.code, "image_too_large")

    def test_picture_over_the_limit_is_rejected(self):
        self.check_rejected(8000, 8000)  # 64 Мп

    def test_enormous_picture_is_rejected_too(self):
        """900 Мп — это 2,7 ГБ в памяти. Такую Pillow не открывает и сам."""
        self.check_rejected(30000, 30000)

    def test_photo_from_a_phone_still_passes(self):
        """48 Мп у современных телефонов — не бомба, такое принимаем."""
        upload = SimpleUploadedFile(
            "IMG_0044.jpg", make_jpeg_declaring_size(8000, 6000), "image/jpeg"
        )
        self.assertEqual(files.validate_upload(upload), ".jpg")

    def test_png_has_a_lower_limit(self):
        """Png разворачивается в память целиком, поэтому порог у него свой."""
        self.check_rejected(8000, 6000)  # 48 Мп: у jpg прошло бы
        upload = SimpleUploadedFile(
            "screen.png", make_png_declaring_size(3840, 2160), "image/png"
        )
        self.assertEqual(files.validate_upload(upload), ".png")

    def test_big_sideways_photo_is_turned_and_shrunk(self):
        """Ужимаем до поворота, и поворот при этом не теряется."""
        upload = SimpleUploadedFile(
            "IMG.jpg",
            make_photo_with_gps(size=(4000, 3000), orientation=6),
            "image/jpeg",
        )
        self.assertEqual(open_prepared(files.prepare_upload(upload)).size, (1500, 2000))


class DisplayNameTests(TestCase):
    """Имя файла едет в заголовок скачивания, поэтому чистим его сразу."""

    def test_line_break_is_removed(self):
        """С переводом строки внутри заголовок ломается и отдача падает в 500."""
        self.assertEqual(files.display_name("solution\n.jpg"), "solution.jpg")

    def test_directories_are_dropped(self):
        self.assertEqual(files.display_name("../../etc/passwd"), "passwd")

    def test_empty_name_gets_a_replacement(self):
        self.assertEqual(files.display_name(""), "file")

    def test_spaces_and_cyrillic_survive(self):
        self.assertEqual(files.display_name("моя работа.pdf"), "моя работа.pdf")

    def test_prepared_file_keeps_a_clean_name(self):
        upload = SimpleUploadedFile(
            "solution\n.jpg", make_image_bytes(), "image/jpeg"
        )
        self.assertEqual(files.prepare_upload(upload).original_name, "solution.jpg")


class TruncatedFileTests(TestCase):
    """Оборванная закачка — понятный отказ, а не OSError наружу.

    Заголовок у такого файла целый, поэтому validate_upload его пропускает
    и обязан пропускать: разворачивать в память что попало нельзя. Обрыв
    вылезает при распаковке, и вот там его и надо перевести в отказ формы —
    иначе в кабинете 500, а в боте молчание.
    """

    def test_truncated_photo_is_rejected_with_a_clear_error(self):
        upload = make_truncated_upload("работа.jpg")

        # По заголовку файл выглядит нормальным — так и должно быть.
        self.assertEqual(files.validate_upload(upload), ".jpg")

        with self.assertRaises(ValidationError) as caught:
            files.prepare_upload(upload)
        self.assertEqual(caught.exception.code, "file_unreadable")
        self.assertIn("работа.jpg", caught.exception.messages[0])
        self.assertIn("ещё раз", caught.exception.messages[0])

    def test_whole_photo_still_goes_through(self):
        """Проверка не должна отказывать целым файлам."""
        prepared = files.prepare_upload(make_upload("целая.jpg", size=(2400, 1800)))
        self.assertEqual(max(open_prepared(prepared).size), files.MAX_IMAGE_SIDE)
