"""Бот: привязка, меню, лента, отзыв, ответ репетитора. §9 ТЗ.

Апдейты идут через настоящий диспетчер: заглушкой подменён только телеграм
(core/tests/telegram.py). Поэтому тесты заодно проверяют порядок роутеров,
сборку альбома и включение пояса — то есть ровно те места, где ошибиться
проще всего.
"""

import asyncio
from datetime import timedelta
from zoneinfo import ZoneInfo

from asgiref.sync import async_to_sync
from django.utils import timezone, translation
from django.utils.formats import date_format

from bot import albums, menu
from bot.context import UserMiddleware
from core import services
from core.choices import AuthorRole, Language
from core.models import Attachment, Message, Review, TelegramLinkCode
from core.tests.base import MediaTestCase, TestCase
from core.tests.factories import (
    make_homework,
    make_image_bytes,
    make_lesson,
    make_student,
    make_tutor,
)
from core.tests.telegram import (
    FakeBot,
    callback_update,
    make_document,
    make_message,
    make_photo,
    make_video,
    message_update,
    shared_dispatcher,
)

STUDENT_CHAT = 100
TUTOR_CHAT = 200
BUENOS_AIRES = "America/Argentina/Buenos_Aires"


class TelegramLinkServiceTests(TestCase):
    """Одноразовый код привязки. §3 ТЗ."""

    def setUp(self):
        super().setUp()
        self.student = make_student()

    def test_new_code_kills_the_previous_one(self):
        first = services.issue_telegram_code(self.student)
        second = services.issue_telegram_code(self.student)

        first.refresh_from_db()
        self.assertIsNotNone(first.used_at, "старый код должен перестать работать")
        self.assertTrue(second.is_valid())

    def test_code_links_the_chat_once(self):
        code = services.issue_telegram_code(self.student).code

        user = services.link_telegram(code, STUDENT_CHAT, "anya")

        self.assertEqual(user.pk, self.student.pk)
        self.student.refresh_from_db()
        self.assertEqual(self.student.telegram_id, STUDENT_CHAT)
        self.assertEqual(self.student.telegram_username, "anya")
        with self.assertRaises(services.TelegramLinkError):
            services.link_telegram(code, STUDENT_CHAT)

    def test_unknown_and_expired_codes_are_refused(self):
        with self.assertRaises(services.TelegramLinkError):
            services.link_telegram("ZZZZZZ", STUDENT_CHAT)

        expired = TelegramLinkCode.objects.create(
            user=self.student,
            code="OLDONE",
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        with self.assertRaises(services.TelegramLinkError):
            services.link_telegram(expired.code, STUDENT_CHAT)

    def test_chat_moves_from_the_previous_owner(self):
        """Один чат не может быть двумя учениками сразу."""
        other = make_student(email="other@test.local", telegram_id=STUDENT_CHAT)

        services.link_telegram(
            services.issue_telegram_code(self.student).code, STUDENT_CHAT
        )

        other.refresh_from_db()
        self.student.refresh_from_db()
        self.assertIsNone(other.telegram_id)
        self.assertEqual(self.student.telegram_id, STUDENT_CHAT)

    def test_archived_student_is_not_recognised(self):
        self.student.telegram_id = STUDENT_CHAT
        self.student.is_archived = True
        self.student.save()
        self.assertIsNone(services.user_by_telegram_id(STUDENT_CHAT))

    def test_unlink(self):
        self.student.telegram_id = STUDENT_CHAT
        self.student.save()
        self.assertTrue(services.unlink_telegram(self.student))
        self.student.refresh_from_db()
        self.assertIsNone(self.student.telegram_id)


class BotTestCase(MediaTestCase):
    """Общая обвязка: диспетчер, поддельный бот, ученик с привязанным чатом."""

    def setUp(self):
        super().setUp()
        # Альбом ждёт остальные фото секунду. В тестах ждать нечего.
        original = albums.COLLECT_DELAY
        albums.COLLECT_DELAY = 0.05
        self.addCleanup(setattr, albums, "COLLECT_DELAY", original)

        self.dispatcher = shared_dispatcher()
        self.bot = FakeBot(files={"photo-1": make_image_bytes()})
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(
            telegram_id=STUDENT_CHAT, timezone=BUENOS_AIRES, language=Language.RU
        )

    def feed(self, update):
        return async_to_sync(self.dispatcher.feed_update)(self.bot, update)

    def feed_together(self, updates):
        """Отдать пачку апдейтов в одном цикле событий.

        Альбом собирается только так: телеграм присылает его части подряд,
        пока первая ещё обрабатывается. Три отдельных feed() — это три
        последовательных цикла, и склеивать было бы нечего.
        """

        async def run():
            return await asyncio.gather(
                *(self.dispatcher.feed_update(self.bot, update) for update in updates)
            )

        return async_to_sync(run)()

    def press(self, source):
        """Нажать кнопку меню — по её подписи на языке пользователя."""
        with translation.override(self.student.language):
            return self.feed(message_update(text=menu.label(source)))


class ContextMiddlewareTests(BotTestCase):
    """Пояс и язык включаются один раз на апдейт, а не в каждом хендлере."""

    def test_language_and_timezone_are_active_inside_the_handler(self):
        self.student.language = Language.ES
        self.student.save()
        seen = {}

        async def handler(event, data):
            seen["language"] = translation.get_language()
            seen["timezone"] = timezone.get_current_timezone_name()
            seen["user"] = data["user"]

        update = message_update(text="привет")
        async_to_sync(UserMiddleware())(
            handler, update, {"event_from_user": update.message.from_user}
        )

        self.assertEqual(seen["language"], Language.ES)
        self.assertEqual(seen["timezone"], BUENOS_AIRES)
        self.assertEqual(seen["user"].pk, self.student.pk)

    def test_nothing_leaks_after_the_update(self):
        """Следующий апдейт не должен унаследовать чужой пояс."""
        self.feed(message_update(text="/start"))
        self.assertNotEqual(timezone.get_current_timezone_name(), BUENOS_AIRES)

    def test_unknown_chat_gets_no_user(self):
        seen = {}

        async def handler(event, data):
            seen["user"] = data["user"]

        update = message_update(text="привет", telegram_id=999)
        async_to_sync(UserMiddleware())(
            handler, update, {"event_from_user": update.message.from_user}
        )
        self.assertIsNone(seen["user"])


class LinkFlowTests(BotTestCase):
    """Привязка по коду из кабинета."""

    def setUp(self):
        super().setUp()
        self.newcomer = make_student(email="new@test.local", full_name="Диего Лопес")

    def test_unknown_chat_is_asked_for_the_code(self):
        self.feed(message_update(text="/start", telegram_id=999, chat_id=999))
        self.assertIn("код из кабинета", self.bot.last_text)

    def test_wrong_code_is_refused(self):
        self.feed(message_update(text="XXXXXX", telegram_id=999, chat_id=999))
        self.assertIn("Код не подошёл", self.bot.last_text)
        self.newcomer.refresh_from_db()
        self.assertIsNone(self.newcomer.telegram_id)

    def test_code_links_the_chat_and_shows_the_menu(self):
        code = services.issue_telegram_code(self.newcomer).code

        self.feed(message_update(text=code, telegram_id=999, chat_id=999))

        self.newcomer.refresh_from_db()
        self.assertEqual(self.newcomer.telegram_id, 999)
        self.assertIn("Диего", self.bot.last_text)

    def test_linked_student_gets_the_menu_on_start(self):
        self.feed(message_update(text="/start"))
        self.assertIn("Здесь расписание", self.bot.last_text)


class MenuTests(BotTestCase):
    """Кнопки меню: расписание, домашка, кабинет."""

    def test_schedule_is_shown_in_the_student_timezone(self):
        starts_at = (timezone.now() + timedelta(days=3)).replace(
            hour=20, minute=0, second=0, microsecond=0
        )
        make_lesson(self.student, starts_at_utc=starts_at)

        self.press(menu.SCHEDULE)

        local = starts_at.astimezone(ZoneInfo(BUENOS_AIRES))
        self.assertIn(f"{local:%H:%M}", self.bot.last_text)
        self.assertNotIn(f"{starts_at:%H:%M}", self.bot.last_text)

    def test_empty_schedule_has_its_own_answer(self):
        self.press(menu.SCHEDULE)
        self.assertIn("Ближайших уроков пока нет", self.bot.last_text)

    def test_homework_shows_text_and_due_date(self):
        homework = make_homework(self.student, text="Параграф 12")
        self.press(menu.HOMEWORK)

        self.assertIn("Параграф 12", self.bot.last_text)
        with translation.override(Language.RU), timezone.override(
            ZoneInfo(BUENOS_AIRES)
        ):
            expected = date_format(timezone.localtime(homework.due_at_utc), "j E")
        self.assertIn(expected, self.bot.last_text)

    def test_empty_homework_has_its_own_answer(self):
        self.press(menu.HOMEWORK)
        self.assertIn("Пока ничего не задано", self.bot.last_text)

    def test_cabinet_button_leads_to_the_site(self):
        from aiogram.methods import SendMessage

        self.press(menu.CABINET)
        sent = [call for call in self.bot.calls if isinstance(call, SendMessage)][-1]
        button = sent.reply_markup.inline_keyboard[0][0]
        self.assertIn("/cabinet/", button.url)


class FeedbackTests(BotTestCase):
    """Всё, что прислали боту, попадает в ту же ленту, что и на сайте."""

    def test_text_lands_in_the_thread(self):
        self.feed(message_update(text="Не понимаю задачу 9"))

        message = Message.objects.get()
        self.assertEqual(message.author, self.student)
        self.assertEqual(message.thread.student, self.student)
        self.assertEqual(message.text, "Не понимаю задачу 9")
        self.assertIn("Отправлено репетитору", self.bot.texts_to(STUDENT_CHAT)[-1])

    def test_photo_becomes_an_attachment(self):
        self.feed(message_update(photo=make_photo(), caption="Вот работа"))

        message = Message.objects.get()
        self.assertEqual(message.text, "Вот работа")
        self.assertEqual(message.attachments.count(), 1)

    def test_album_becomes_one_message(self):
        """Пять фото подряд — одно сообщение с пятью файлами (§15 ТЗ)."""
        self.bot.files = {f"photo-{n}": make_image_bytes() for n in range(3)}
        self.feed_together(
            [
                message_update(
                    photo=make_photo(f"photo-{n}"),
                    media_group_id="album-1",
                    caption="Работа" if n == 0 else None,
                )
                for n in range(3)
            ]
        )

        message = Message.objects.get()
        self.assertEqual(message.attachments.count(), 3)
        self.assertEqual(message.text, "Работа")

    def test_forbidden_file_type_is_refused(self):
        """Ограничения у бота и у сайта одни и те же (§13 ТЗ)."""
        self.bot.files = {"doc-1": b"MZ\x00\x00"}
        self.feed(
            message_update(document=make_document(file_name="virus.exe"), caption="вот")
        )

        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Attachment.objects.count(), 0)
        self.assertIn("не принимаем", self.bot.last_text)

    def test_video_is_not_accepted_but_explained(self):
        self.feed(message_update(video=make_video()))

        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Принимаю текст", self.bot.last_text)

    def test_files_sent_to_a_homework_are_a_submission(self):
        homework = make_homework(self.student)
        self.press(menu.SEND)
        self.feed(callback_update(f"send:{homework.pk}"))
        self.feed(message_update(photo=make_photo(), caption="Готово"))

        message = Message.objects.get()
        self.assertEqual(message.homework, homework)
        self.assertTrue(message.is_submission)

    def test_binding_to_homework_holds_for_one_message_only(self):
        homework = make_homework(self.student)
        self.press(menu.SEND)
        self.feed(callback_update(f"send:{homework.pk}"))
        self.feed(message_update(photo=make_photo(), caption="Готово"))
        self.feed(message_update(text="а это уже вопрос"))

        last = Message.objects.order_by("created_at").last()
        self.assertIsNone(last.homework)
        self.assertFalse(last.is_submission)

    def test_other_students_homework_is_not_accepted(self):
        """Кнопку можно подделать, поэтому домашка ищется среди своих (§13 ТЗ)."""
        stranger = make_student(email="stranger@test.local")
        alien = make_homework(stranger)

        self.press(menu.SEND)
        self.feed(callback_update(f"send:{alien.pk}"))
        self.feed(message_update(text="работа"))

        message = Message.objects.get(thread__student=self.student)
        self.assertIsNone(message.homework)

    def test_unknown_command_does_not_become_a_message(self):
        self.feed(message_update(text="/tomorrow"))
        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Такой команды нет", self.bot.last_text)


class TutorReplyTests(BotTestCase):
    """Репетитор отвечает ученику реплаем прямо в чате. §9 ТЗ."""

    def test_tutor_is_notified_with_a_mark(self):
        self.feed(message_update(text="Не понимаю задачу 9"))

        to_tutor = self.bot.texts_to(TUTOR_CHAT)
        self.assertTrue(to_tutor)
        self.assertIn(f"#{self.student.pk}", to_tutor[-1])

    def test_reply_lands_in_the_student_thread(self):
        notice = make_message(
            text=f"Сообщение в ленте · Аня · #{self.student.pk}", chat_id=TUTOR_CHAT
        )
        self.feed(
            message_update(
                text="Посмотри пример на странице 40",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=notice,
            )
        )

        message = Message.objects.get()
        self.assertEqual(message.author, self.tutor)
        self.assertEqual(message.thread.student, self.student)
        # Ученику ушла копия: лента одна, и она в двух местах сразу.
        self.assertTrue(self.bot.texts_to(STUDENT_CHAT))

    def test_reply_without_a_mark_is_explained(self):
        self.feed(
            message_update(
                text="ответ",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=make_message(text="просто текст", chat_id=TUTOR_CHAT),
            )
        )

        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("реплаем", self.bot.last_text)


class ReviewTests(BotTestCase):
    """Отзыв: звёзды, текст, кто пишет, подписываться ли. §7 и §9 ТЗ."""

    def test_full_flow_saves_the_review(self):
        self.press(menu.REVIEW)
        self.feed(callback_update("review:rate:5"))
        self.feed(message_update(text="Стало понятно, спасибо!"))
        self.feed(callback_update(f"review:author:{AuthorRole.PARENT}"))
        self.feed(callback_update("review:anon:yes"))

        review = Review.objects.get()
        self.assertEqual(review.student, self.student)
        self.assertEqual(review.rating, 5)
        self.assertEqual(review.text, "Стало понятно, спасибо!")
        self.assertEqual(review.author_role, AuthorRole.PARENT)
        self.assertTrue(review.is_anonymous)
        self.assertFalse(review.is_published, "публикует репетитор, не ученик")
        self.assertEqual(Message.objects.count(), 0, "отзыв — не сообщение в ленте")

    def test_menu_button_cancels_an_unfinished_review(self):
        self.press(menu.REVIEW)
        self.feed(callback_update("review:rate:4"))
        self.press(menu.HOMEWORK)
        self.feed(message_update(text="а когда следующий урок?"))

        self.assertEqual(Review.objects.count(), 0)
        # Текст ушёл в ленту, а не в недописанный отзыв.
        self.assertEqual(Message.objects.get().text, "а когда следующий урок?")
