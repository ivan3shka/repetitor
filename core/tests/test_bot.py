"""Бот: привязка, меню, лента, отзыв, ответ репетитора. §9 ТЗ.

Апдейты идут через настоящий диспетчер: заглушкой подменён только телеграм
(core/tests/telegram.py). Поэтому тесты заодно проверяют порядок роутеров,
сборку альбома и включение пояса — то есть ровно те места, где ошибиться
проще всего.
"""

import asyncio
from datetime import timedelta
from zoneinfo import ZoneInfo

from aiogram.methods import SendMessage
from asgiref.sync import async_to_sync
from django.utils import timezone, translation
from django.utils.formats import date_format

from bot import albums, drafts, menu, texts
from bot.context import UserMiddleware
from bot.handlers.feedback import SEND_NOW
from core import files, notifications, services
from core.choices import (
    ActionKind,
    AuthorRole,
    Language,
    NotificationKind,
    RequestKind,
)
from core.models import (
    Attachment,
    Message,
    Notification,
    RescheduleRequest,
    Review,
    TelegramLinkCode,
)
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
    make_sticker,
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

        # Таймеры автоотправки живут в памяти процесса и переживают тест.
        self.addCleanup(drafts.forget_all)
        # Таймер автоотправки в тестах не заводим: у каждого feed() свой цикл
        # событий, и он закрывается раньше, чем таймер успевает сработать.
        # Тест про сам таймер (DraftAutoSendTests) включает его обратно.
        self.real_arm = drafts.arm
        drafts.arm = lambda *args, **kwargs: None
        self.addCleanup(setattr, drafts, "arm", self.real_arm)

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

    def press(self, source, telegram_id=STUDENT_CHAT):
        """Нажать кнопку меню — по её подписи."""
        with translation.override(Language.RU):
            return self.feed(
                message_update(
                    text=menu.label(source),
                    telegram_id=telegram_id,
                    chat_id=telegram_id,
                )
            )

    def press_as_tutor(self, source):
        return self.press(source, telegram_id=TUTOR_CHAT)

    def send_to_feed(self, **kwargs):
        """Пройти отправку целиком: кнопка меню, сообщение, «Отправить».

        Просто написать текст мало: бот сначала переспрашивает, вопрос это
        или случайная фраза, а потом копит присланное до подтверждения.
        """
        self.press(menu.SEND)
        self.feed(message_update(**kwargs))
        return self.submit_draft()

    def submit_draft(self, telegram_id=STUDENT_CHAT):
        """Нажать «Отправить» под накопленным черновиком."""
        return self.feed(
            callback_update(SEND_NOW, telegram_id=telegram_id, chat_id=telegram_id)
        )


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
        self.assertIn("Подключить Telegram", self.bot.last_text)

    def test_wrong_code_is_refused(self):
        self.feed(message_update(text="XXXXXXXX", telegram_id=999, chat_id=999))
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
        self.press(menu.CABINET)
        sent = [call for call in self.bot.calls if isinstance(call, SendMessage)][-1]
        button = sent.reply_markup.inline_keyboard[0][0]
        self.assertIn("/cabinet/", button.url)


class FeedbackTests(BotTestCase):
    """Всё, что прислали боту, попадает в ту же ленту, что и на сайте."""

    def test_text_lands_in_the_thread(self):
        self.send_to_feed(text="Не понимаю задачу 9")

        message = Message.objects.get()
        self.assertEqual(message.author, self.student)
        self.assertEqual(message.thread.student, self.student)
        self.assertEqual(message.text, "Не понимаю задачу 9")
        self.assertIn("Отправлено репетитору", self.bot.texts_to(STUDENT_CHAT)[-1])

    def test_photo_becomes_an_attachment(self):
        self.feed(message_update(photo=make_photo(), caption="Вот работа"))
        self.submit_draft()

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
        self.submit_draft()

        message = Message.objects.get()
        self.assertEqual(message.attachments.count(), 3)
        self.assertEqual(message.text, "Работа")

    def test_forbidden_file_type_is_refused(self):
        """Ограничения у бота и у сайта одни и те же (§13 ТЗ)."""
        self.bot.files = {"doc-1": b"MZ\x00\x00"}
        self.feed(
            message_update(document=make_document(file_name="virus.exe"), caption="")
        )
        self.assertIn("не принимаем", self.bot.last_text)
        self.submit_draft()

        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Attachment.objects.count(), 0)

    def test_heavy_file_is_not_downloaded_at_all(self):
        """Вес смотрим по метаданным апдейта — в память такой файл не попадает.

        У поддельного бота этого файла нет вовсе: попытка скачать уронила бы
        тест. Значит, скачивания и не было (§13 ТЗ).
        """
        self.bot.files = {}
        self.feed(
            message_update(
                document=make_document(
                    file_name="scan.pdf", file_size=20 * 1024 * 1024
                )
            )
        )

        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Attachment.objects.count(), 0)
        self.assertIn("scan.pdf", self.bot.last_text)
        self.assertIn("слишком тяжёлое", self.bot.last_text)

    def test_heavy_file_does_not_take_the_rest_of_the_album_with_it(self):
        """Фото из той же пачки доедет, про пропущенное скажем отдельно."""
        self.feed_together(
            [
                message_update(photo=make_photo(), media_group_id="album-2"),
                message_update(
                    document=make_document(
                        file_name="scan.pdf", file_size=20 * 1024 * 1024
                    ),
                    media_group_id="album-2",
                ),
            ]
        )
        # Про пропущенный файл говорим сразу, ещё до отправки.
        self.assertIn("scan.pdf", self.bot.last_text)
        self.submit_draft()

        message = Message.objects.get()
        self.assertEqual(message.attachments.count(), 1)

    def test_video_is_not_accepted_but_explained(self):
        self.feed(message_update(video=make_video()))

        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Принимаю текст", self.bot.last_text)

    def test_files_sent_to_a_homework_are_a_submission(self):
        homework = make_homework(self.student)
        self.press(menu.SEND)
        self.feed(callback_update(f"send:{homework.pk}"))
        self.feed(message_update(photo=make_photo(), caption="Готово"))
        self.submit_draft()

        message = Message.objects.get()
        self.assertEqual(message.homework, homework)
        self.assertTrue(message.is_submission)

    def test_binding_to_homework_holds_for_one_message_only(self):
        homework = make_homework(self.student)
        self.press(menu.SEND)
        self.feed(callback_update(f"send:{homework.pk}"))
        self.feed(message_update(photo=make_photo(), caption="Готово"))
        self.submit_draft()

        self.send_to_feed(text="а это уже вопрос")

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
        self.submit_draft()

        message = Message.objects.get(thread__student=self.student)
        self.assertIsNone(message.homework)

    def test_unknown_command_does_not_become_a_message(self):
        self.feed(message_update(text="/tomorrow"))
        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Такой команды нет", " ".join(self.bot.texts))


class DraftTests(BotTestCase):
    """Присланное копится и уходит одной работой. §9 ТЗ (правка по итогам проверки).

    Раньше каждое сообщение уезжало репетитору отдельно: ученик снимал тетрадь
    страницу за страницей, а в ленте появлялось пять записей об одной работе.
    """

    def test_nothing_leaves_until_send_is_pressed(self):
        self.press(menu.SEND)
        self.feed(message_update(text="Вот первая страница"))

        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Принял", self.bot.last_text)
        self.assertIn("Отправить", self.bot.last_text)

    def test_several_messages_become_one(self):
        self.press(menu.SEND)
        self.feed(message_update(text="Вот работа"))
        self.bot.files = {"photo-2": make_image_bytes()}
        self.feed(message_update(photo=make_photo("photo-2")))
        self.feed(message_update(text="и ещё вопрос по задаче 4"))
        self.submit_draft()

        message = Message.objects.get()
        self.assertEqual(message.text, "Вот работа\nи ещё вопрос по задаче 4")
        self.assertEqual(message.attachments.count(), 1)

    def test_send_button_answers_once(self):
        """Второе нажатие той же кнопки не отправляет то же самое ещё раз."""
        self.send_to_feed(text="работа")
        self.submit_draft()

        self.assertEqual(Message.objects.count(), 1)
        self.assertIn("Уже отправлено", self.bot.last_text)

    def test_homework_binding_survives_the_whole_draft(self):
        """Домашку выбирают один раз — до всех страниц работы."""
        homework = make_homework(self.student)
        self.press(menu.SEND)
        self.feed(callback_update(f"send:{homework.pk}"))
        self.feed(message_update(photo=make_photo(), caption="Страница 1"))
        self.bot.files = {"photo-2": make_image_bytes()}
        self.feed(message_update(photo=make_photo("photo-2")))
        self.submit_draft()

        message = Message.objects.get()
        self.assertEqual(message.homework, homework)
        self.assertTrue(message.is_submission)
        self.assertEqual(message.attachments.count(), 2)

    def test_files_over_the_limit_are_refused_at_once(self):
        """Одиннадцатый файл не примем и скажем об этом сразу, а не через две минуты."""
        self.press(menu.SEND)
        for number in range(files.MAX_FILES + 1):
            name = f"photo-{number}"
            self.bot.files = {name: make_image_bytes()}
            self.feed(message_update(photo=make_photo(name)))

        self.assertIn("не взял", self.bot.last_text)
        self.submit_draft()
        self.assertEqual(Message.objects.get().attachments.count(), files.MAX_FILES)

    def test_draft_of_one_student_does_not_reach_another(self):
        """Черновики лежат по чатам, а не в куче (§13 ТЗ)."""
        other = make_student(email="other@test.local", telegram_id=300)
        self.press(menu.SEND)
        self.feed(message_update(text="моя работа"))

        self.press(menu.SEND, telegram_id=300)
        self.feed(message_update(text="чужая работа", telegram_id=300, chat_id=300))
        self.submit_draft(telegram_id=300)

        message = Message.objects.get()
        self.assertEqual(message.thread.student, other)
        self.assertEqual(message.text, "чужая работа")


class DraftAutoSendTests(BotTestCase):
    """Работа не должна зависнуть неотправленной: через две минуты уходит сама."""

    def setUp(self):
        super().setUp()
        # Возвращаем настоящий таймер (обвязка его отключает) и укорачиваем
        # ожидание: смысл проверки в том, что он срабатывает, а не в двух минутах.
        drafts.arm = self.real_arm
        original_delay = drafts.AUTO_SEND_DELAY
        drafts.AUTO_SEND_DELAY = 0.05
        self.addCleanup(setattr, drafts, "AUTO_SEND_DELAY", original_delay)

    def test_unconfirmed_draft_leaves_by_itself(self):
        async def run():
            await self.dispatcher.feed_update(
                self.bot, message_update(text=menu.label(menu.SEND))
            )
            await self.dispatcher.feed_update(
                self.bot, message_update(text="Вот работа, кнопку не нажимаю")
            )
            # Ждём таймер. Сон длиннее задержки: задаче надо ещё сходить в базу.
            await asyncio.sleep(0.5)

        with translation.override(Language.RU):
            async_to_sync(run)()

        message = Message.objects.get()
        self.assertEqual(message.text, "Вот работа, кнопку не нажимаю")
        self.assertIn("Прошло две минуты", self.bot.texts_to(STUDENT_CHAT)[-1])

    def test_new_message_pushes_the_timer_further(self):
        """Пока ученик досылает страницы, автоотправка отодвигается."""

        async def run():
            await self.dispatcher.feed_update(
                self.bot, message_update(text=menu.label(menu.SEND))
            )
            await self.dispatcher.feed_update(self.bot, message_update(text="страница 1"))
            await asyncio.sleep(0.03)
            await self.dispatcher.feed_update(self.bot, message_update(text="страница 2"))
            await asyncio.sleep(0.5)

        with translation.override(Language.RU):
            async_to_sync(run)()

        message = Message.objects.get()
        self.assertEqual(message.text, "страница 1\nстраница 2")


class UnreadableFileTests(BotTestCase):
    """Файл, который не прочитался, — это ответ в чат, а не молчание.

    Оба случая раньше кончались одинаково: исключение доходило до aiogram,
    тот писал его в лог, и на этом всё. Ученик был уверен, что работу сдал.
    """

    def test_download_failure_is_reported_to_the_student(self):
        self.bot = FakeBot(broken={"photo-1"})
        self.feed(message_update(photo=make_photo(), caption=""))

        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Не получилось прочитать", self.bot.last_text)
        self.assertIn("ещё раз", self.bot.last_text)

    def test_caption_survives_a_download_failure(self):
        """Подпись не теряем, но про непрочитанный файл говорим."""
        self.bot = FakeBot(broken={"photo-1"})
        self.feed(message_update(photo=make_photo(), caption="Вот задача 4"))
        self.assertIn("Не получилось прочитать", self.bot.last_text)
        self.submit_draft()

        message = Message.objects.get()
        self.assertEqual(message.text, "Вот задача 4")
        self.assertEqual(Attachment.objects.count(), 0)

    def test_truncated_photo_is_reported_to_the_student(self):
        """Файл доехал, но распаковаться не смог — говорим сразу, подпись цела."""
        whole = make_image_bytes("JPEG", (2400, 1800))
        self.bot = FakeBot(files={"photo-1": whole[: len(whole) // 2]})

        self.feed(message_update(photo=make_photo(), caption="Работа"))
        self.assertIn("не удалось прочитать", self.bot.last_text)
        self.submit_draft()

        self.assertEqual(Message.objects.get().text, "Работа")
        self.assertEqual(Attachment.objects.count(), 0)

    def test_good_photo_still_goes_through(self):
        """Правило не должно отказывать целым файлам."""
        self.bot = FakeBot(files={"photo-1": make_image_bytes("JPEG", (2400, 1800))})
        self.feed(message_update(photo=make_photo(), caption="Работа"))
        self.submit_draft()

        self.assertEqual(Attachment.objects.count(), 1)
        self.assertIn("Отправлено репетитору", self.bot.last_text)


class TutorReplyTests(BotTestCase):
    """Репетитор отвечает ученику реплаем прямо в чате. §9 ТЗ."""

    def test_tutor_notification_is_queued_not_sent_by_the_bot(self):
        """Бот сам ничего не пересылает: уведомление уходит из очереди (§10 ТЗ).

        Иначе путей отправки было бы два, и репетитор получал бы каждое
        сообщение дважды — от бота и от разбора очереди.
        """
        self.send_to_feed(text="Не понимаю задачу 9")

        self.assertEqual(self.bot.texts_to(TUTOR_CHAT), [])
        notification = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE)
        self.assertEqual(notification.user, self.tutor)
        self.assertIn(f"#{self.student.pk}", notification.text)
        self.assertIn("Не понимаю задачу 9", notification.text)

    def test_reply_lands_in_the_student_thread(self):
        notice = make_message(
            text=f"#{self.student.pk} · Сообщение в ленте · Аня", chat_id=TUTOR_CHAT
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
        # Ученику ответ придёт из очереди, а не прямо отсюда: лента одна,
        # и путь наружу у неё тоже один (§10 ТЗ).
        self.assertEqual(self.bot.texts_to(STUDENT_CHAT), [])
        self.assertTrue(
            Notification.objects.filter(
                user=self.student, kind=NotificationKind.THREAD_REPLY
            ).exists()
        )

    def test_reply_marks_the_thread_read_for_the_tutor(self):
        """Ответил — значит, прочитал.

        Гасить счётчик из бота было некому, и ответ репетитора не убирал ленту
        из «Непрочитанных»: она висела там навсегда. В админке страница ленты
        гасит его сама, и разъезжаться этому нельзя.
        """
        self.send_to_feed(text="Не понимаю задачу 9")
        thread = services.get_thread(self.student)
        self.assertEqual(thread.unread_for_tutor, 1)

        self.feed(
            message_update(
                text="Посмотри пример на странице 40",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=make_message(
                    text=f"#{self.student.pk} · Сообщение в ленте · Аня",
                    chat_id=TUTOR_CHAT,
                ),
            )
        )

        thread.refresh_from_db()
        self.assertEqual(thread.unread_for_tutor, 0)
        self.assertEqual(
            services.unread_threads(), [], "лента ушла из «Непрочитанных»"
        )

    def test_reply_to_a_homework_notice_is_a_check(self):
        """Ответ по домашке — «домашка проверена», откуда бы он ни пришёл.

        Из админки это событие получалось, из бота — нет: там ответ всегда
        уходил как обычный ответ в ленте. В §10 ТЗ это два разных события,
        и зависеть они должны от того, на что отвечают.
        """
        homework = make_homework(self.student)
        services.post_message(
            student=self.student,
            author=self.student,
            text="Вот моя работа",
            homework=homework,
            is_submission=True,
        )
        notice = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE).text
        self.assertIn(f"#дз{homework.pk}", notice, "пометка домашки в уведомлении")

        self.feed(
            message_update(
                text="Всё верно",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=make_message(text=notice, chat_id=TUTOR_CHAT),
            )
        )

        reply = Message.objects.get(author=self.tutor)
        self.assertEqual(reply.homework, homework)
        self.assertTrue(
            Notification.objects.filter(
                user=self.student, kind=NotificationKind.HOMEWORK_CHECKED
            ).exists()
        )

    def test_reply_without_a_homework_mark_stays_a_thread_reply(self):
        """Вопрос без домашки так вопросом и остаётся."""
        self.send_to_feed(text="А когда контрольная?")
        notice = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE).text

        self.feed(
            message_update(
                text="В пятницу",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=make_message(text=notice, chat_id=TUTOR_CHAT),
            )
        )

        reply = Message.objects.get(author=self.tutor)
        self.assertIsNone(reply.homework)
        self.assertTrue(
            Notification.objects.filter(
                user=self.student, kind=NotificationKind.THREAD_REPLY
            ).exists()
        )

    def test_a_foreign_homework_mark_is_ignored(self):
        """Номер домашки приезжает текстом, а текст подделывается (§13 ТЗ).

        Заодно проверяем, что две пометки в одном сообщении не путаются:
        ответ всё равно уходит тому ученику, чей номер стоит первым.
        """
        other = make_student(email="boris@test.local")
        foreign = make_homework(other)

        self.feed(
            message_update(
                text="Всё верно",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=make_message(
                    text=(
                        f"#{self.student.pk} #дз{foreign.pk} · "
                        "Сообщение в ленте · Аня"
                    ),
                    chat_id=TUTOR_CHAT,
                ),
            )
        )

        reply = Message.objects.get(author=self.tutor)
        self.assertEqual(reply.thread.student, self.student)
        self.assertIsNone(reply.homework, "чужая домашка не подцепится")

    def reply_to(self, text):
        self.feed(
            message_update(
                text="ответ",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=make_message(text=text, chat_id=TUTOR_CHAT),
            )
        )

    def test_a_number_in_the_name_does_not_steal_the_reply(self):
        """Имя ученик пишет сам: «Аня #3» не должна увести ответ ученику №3."""
        other = make_student(email="boris@test.local")
        self.student.full_name = f"#{other.pk} · Аня #{other.pk}"
        self.student.save(update_fields=["full_name"])
        self.send_to_feed(text=f"#{other.pk} · вопрос")
        notice = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE).text
        # Карточку берём до ответа: после него лента уйдёт из непрочитанных.
        card = texts.unread_card(services.unread_threads()[0])

        for text in (notice, card):
            with self.subTest(text=text):
                Message.objects.filter(author=self.tutor).delete()
                self.reply_to(text)
                answer = Message.objects.get(author=self.tutor)
                self.assertEqual(answer.thread.student, self.student)

    def test_a_homework_number_in_the_question_does_not_check_it(self):
        """«#дз5» в тексте вопроса — просто слова, домашка не проверена."""
        homework = make_homework(self.student)
        self.send_to_feed(text=f"#дз{homework.pk} не понимаю")
        notice = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE).text

        self.reply_to(notice)

        self.assertIsNone(Message.objects.get(author=self.tutor).homework)

    def test_other_notices_never_address_a_student(self):
        """Перенос и его сводка — с чужими словами, но без адресата.

        Имя нарочно выглядит как настоящая пометка: если сообщение начнётся
        с него, ответ уйдёт не тому.
        """
        other = make_student(email="boris@test.local")
        self.student.full_name = f"#{other.pk} · Аня"
        self.student.save(update_fields=["full_name"])
        lesson = make_lesson(self.student)

        for kind, wanted in (
            (RequestKind.MOVE, lesson.starts_at_utc + timedelta(days=1)),
            (RequestKind.CANCEL, None),
        ):
            request = RescheduleRequest(
                lesson=lesson,
                kind=kind,
                requested_starts_at_utc=wanted,
                student_comment=f"#{other.pk} · прошу",
            )
            for text in (
                notifications.reschedule_request(self.tutor, request),
                texts.reschedule_summary(request),
            ):
                with self.subTest(text=text):
                    self.reply_to(text)
                    self.assertEqual(Message.objects.count(), 0)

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
        self.assertIn("#42", self.bot.last_text)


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
        # Текст не стал ни отзывом, ни молчанием: бот переспросил.
        self.assertIn("Отправить это репетитору?", self.bot.last_text)


class LostMessageTests(BotTestCase):
    """Бот не молчит никогда: на непонятное он переспрашивает."""

    def test_stray_text_is_not_sent_silently(self):
        self.feed(message_update(text="а когда каникулы"))

        self.assertEqual(Message.objects.count(), 0, "случайная фраза не уходит в ленту")
        self.assertIn("Отправить это репетитору?", self.bot.last_text)

    def test_stray_text_offers_buttons(self):
        self.feed(message_update(text="а когда каникулы"))

        sent = [call for call in self.bot.calls if isinstance(call, SendMessage)][-1]
        data = [
            button.callback_data
            for row in sent.reply_markup.inline_keyboard
            for button in row
        ]
        self.assertEqual(data, ["ask:send", "ask:schedule", "ask:menu"])

    def test_yes_sends_what_was_typed(self):
        """Переспросили — но переписывать вопрос заново не надо."""
        self.feed(message_update(text="а когда каникулы"))
        self.feed(callback_update("ask:send"))

        message = Message.objects.get()
        self.assertEqual(message.text, "а когда каникулы")
        self.assertEqual(message.author, self.student)
        # Репетитору вопрос уйдёт из очереди, а не прямо отсюда (§10 ТЗ).
        self.assertTrue(
            Notification.objects.filter(
                user=self.tutor, kind=NotificationKind.NEW_MESSAGE
            ).exists(),
            "репетитор узнает о вопросе",
        )

    def test_a_refused_send_is_explained_not_swallowed(self):
        """Упёрлись в лимит — говорим об этом.

        Раньше отказ services доходил до aiogram, тот писал его в лог, и на
        этом всё: человек нажал «Да, отправить» и не получил ничего. Ровно то
        молчание, ради которого этот роутер и написан.
        """
        limit, _window = services.ACTION_LIMITS[ActionKind.MESSAGE]
        for number in range(limit):
            services.post_message(
                student=self.student, author=self.student, text=f"вопрос {number}"
            )

        self.feed(message_update(text="а когда каникулы"))
        self.feed(callback_update("ask:send"))

        self.assertIn("Слишком много сообщений", self.bot.last_text)
        self.assertFalse(
            Message.objects.filter(text="а когда каникулы").exists(),
            "сообщение в ленту не ушло",
        )

    def test_schedule_button_shows_the_schedule(self):
        self.feed(message_update(text="а когда каникулы"))
        self.feed(callback_update("ask:schedule"))

        self.assertIn("Ближайших уроков пока нет", self.bot.last_text)

    def test_menu_button_shows_the_menu(self):
        self.feed(message_update(text="а когда каникулы"))
        self.feed(callback_update("ask:menu"))

        sent = [call for call in self.bot.calls if isinstance(call, SendMessage)][-1]
        labels = [
            button.text for row in sent.reply_markup.keyboard for button in row
        ]
        self.assertIn("Домашка", labels)

    def test_sticker_gets_an_answer_too(self):
        self.feed(message_update(sticker=make_sticker()))

        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Не понял", self.bot.last_text)

    def test_tutor_is_reminded_how_to_answer(self):
        self.feed(
            message_update(text="ага", telegram_id=TUTOR_CHAT, chat_id=TUTOR_CHAT)
        )

        self.assertIn("«Ответить»", self.bot.last_text)
        self.assertEqual(Message.objects.count(), 0)

    def test_stale_button_is_explained(self):
        """Кнопка из старого сообщения после перезапуска бота."""
        self.feed(callback_update("review:rate:5"))

        self.assertIn("уже не работает", self.bot.last_text)

    def test_stranger_is_reminded_about_the_code(self):
        self.feed(message_update(text="привет, а это кто", telegram_id=999, chat_id=999))

        self.assertIn("Подключить Telegram", self.bot.last_text)


class MenuEverywhereTests(BotTestCase):
    """/menu и кнопка «Меню» — выход из любого тупика. Любая роль, любой шаг."""

    def test_command_breaks_out_of_the_review(self):
        self.press(menu.REVIEW)
        self.feed(callback_update("review:rate:4"))

        self.feed(message_update(text="/menu"))
        self.feed(message_update(text="Стало понятно"))

        self.assertEqual(Review.objects.count(), 0, "отзыв отменён")
        # Текст после выхода из отзыва — обычная фраза, о ней и переспросили.
        self.assertIn("Отправить это репетитору?", self.bot.last_text)

    def test_button_works_while_sending(self):
        self.press(menu.SEND)
        self.press(menu.MENU)
        self.feed(message_update(text="просто мысли вслух"))

        self.assertEqual(Message.objects.count(), 0)
        self.assertIn("Отправить это репетитору?", self.bot.last_text)

    def test_tutor_has_the_menu_too(self):
        self.press_as_tutor(menu.MENU)

        sent = [call for call in self.bot.calls if isinstance(call, SendMessage)][-1]
        labels = [button.text for row in sent.reply_markup.keyboard for button in row]
        self.assertIn("Непрочитанные", labels)
        self.assertIn("Меню", labels)

    def test_command_from_a_stranger_asks_for_the_code(self):
        self.feed(message_update(text="/menu", telegram_id=999, chat_id=999))
        self.assertIn("Подключить Telegram", self.bot.last_text)


class TutorMenuTests(BotTestCase):
    """Меню репетитора: непрочитанные, сегодня и завтра, ученики."""

    def setUp(self):
        super().setUp()
        self.tutor.timezone = "Europe/Madrid"
        self.tutor.save()

    def test_greeting_shows_the_tutor_keyboard(self):
        self.feed(message_update(text="/start", telegram_id=TUTOR_CHAT, chat_id=TUTOR_CHAT))

        sent = [call for call in self.bot.calls if isinstance(call, SendMessage)][-1]
        labels = [button.text for row in sent.reply_markup.keyboard for button in row]
        self.assertIn("Сегодня и завтра", labels)

    def test_unread_lists_students_with_a_mark(self):
        self.send_to_feed(text="Не понимаю задачу 9")
        self.bot.calls.clear()

        self.press_as_tutor(menu.UNREAD)

        to_tutor = "\n".join(self.bot.texts_to(TUTOR_CHAT))
        self.assertIn("Ждут ответа: 1", to_tutor)
        self.assertIn(f"#{self.student.pk}", to_tutor)
        self.assertIn("Не понимаю задачу 9", to_tutor)

    def test_unread_is_empty_when_everything_is_answered(self):
        self.press_as_tutor(menu.UNREAD)
        self.assertIn("Непрочитанных нет", self.bot.last_text)

    def test_unread_card_can_be_answered_by_reply(self):
        """Список непрочитанных — рабочий: на карточку отвечают реплаем."""
        self.send_to_feed(text="Не понимаю задачу 9")
        self.press_as_tutor(menu.UNREAD)
        card = self.bot.texts_to(TUTOR_CHAT)[-1]

        self.feed(
            message_update(
                text="Смотри пример на странице 40",
                telegram_id=TUTOR_CHAT,
                chat_id=TUTOR_CHAT,
                reply_to_message=make_message(text=card, chat_id=TUTOR_CHAT),
            )
        )

        answer = Message.objects.order_by("created_at").last()
        self.assertEqual(answer.author, self.tutor)
        self.assertEqual(answer.thread.student, self.student)

    def test_today_and_tomorrow_are_shown_in_the_tutor_timezone(self):
        tutor_tz = ZoneInfo(self.tutor.timezone)
        tomorrow = (timezone.now().astimezone(tutor_tz) + timedelta(days=1)).replace(
            hour=12, minute=0, second=0, microsecond=0
        )
        make_lesson(self.student, starts_at_utc=tomorrow)

        self.press_as_tutor(menu.TODAY)

        text = self.bot.last_text
        self.assertIn("Сегодня", text)
        self.assertIn("Завтра", text)
        self.assertIn("12:00", text)
        self.assertIn("Анна Соколова", text)

    def test_empty_day_says_so(self):
        self.press_as_tutor(menu.TODAY)
        self.assertIn("уроков нет", self.bot.last_text)

    def test_students_list_shows_the_next_lesson(self):
        starts_at = timezone.now() + timedelta(days=2)
        make_lesson(self.student, starts_at_utc=starts_at)
        make_student(email="diego@test.local", full_name="Диего Лопес")

        self.press_as_tutor(menu.STUDENTS)

        text = self.bot.last_text
        self.assertIn("Анна Соколова", text)
        self.assertIn("Диего Лопес", text)
        self.assertIn("уроков не запланировано", text)

    def test_archived_student_is_not_listed(self):
        make_student(
            email="gone@test.local", full_name="Ушедший Ученик", is_archived=True
        )
        self.press_as_tutor(menu.STUDENTS)
        self.assertNotIn("Ушедший", self.bot.last_text)


class CallbackDataTests(BotTestCase):
    """callback_data приходит от клиента и подделывается как поле формы.

    Кнопку рисовали мы, но в апдейт можно положить любую строку. Раньше
    хендлеры звали int() прямо на куске данных: «review:rate:99» клал в базу
    оценку 99 мимо валидаторов поля, а длинная строка в роли автора роняла
    хендлер ошибкой базы.
    """

    def _leave_review(self, rating_data, author_data=None):
        self.press(menu.REVIEW)
        self.feed(callback_update(rating_data))
        self.feed(message_update(text="Текст отзыва"))
        self.feed(callback_update(author_data or f"review:author:{AuthorRole.STUDENT}"))
        self.feed(callback_update("review:anon:no"))

    def test_rating_out_of_range_does_not_reach_the_database(self):
        self._leave_review("review:rate:99")
        self.assertEqual(Review.objects.count(), 0)

    def test_rating_out_of_range_gets_an_answer(self):
        self.press(menu.REVIEW)
        self.feed(callback_update("review:rate:99"))
        self.assertIn("Не понял эту кнопку", self.bot.last_text)

    def test_rating_that_is_not_a_number_does_not_crash(self):
        self.press(menu.REVIEW)
        self.feed(callback_update("review:rate:пять"))
        self.assertEqual(Review.objects.count(), 0)
        self.assertIn("Не понял эту кнопку", self.bot.last_text)

    def test_long_author_role_does_not_crash_the_handler(self):
        self._leave_review("review:rate:5", author_data="review:author:" + "A" * 50)
        self.assertEqual(Review.objects.count(), 0)

    def test_unknown_author_role_is_refused(self):
        self._leave_review("review:rate:5", author_data="review:author:директор")
        self.assertEqual(Review.objects.count(), 0)

    def test_a_normal_review_still_goes_through(self):
        """Проверки не должны сломать обычный путь."""
        self._leave_review("review:rate:5")
        review = Review.objects.get()
        self.assertEqual(review.rating, 5)
        self.assertEqual(review.author_role, AuthorRole.STUDENT)

    def test_homework_id_that_is_not_a_number_does_not_crash(self):
        make_homework(self.student)
        self.press(menu.SEND)
        self.feed(callback_update("send:не число"))
        self.assertIn("Не понял эту кнопку", self.bot.last_text)

    def test_lesson_id_that_is_not_a_number_does_not_crash(self):
        make_lesson(self.student)
        self.feed(callback_update("resched:pick:абв"))
        self.assertIn("Не нашёл такого урока", self.bot.last_text)

    def test_broken_slot_button_does_not_crash(self):
        lesson = make_lesson(self.student)
        self.feed(callback_update(f"resched:slot:{lesson.pk}"))
        self.assertIn("Не понял эту кнопку", self.bot.last_text)

    def test_slot_that_is_not_a_time_does_not_crash(self):
        lesson = make_lesson(self.student)
        self.feed(callback_update(f"resched:slot:{lesson.pk}:вчера"))
        self.feed(callback_update("resched:nocomment"))
        self.assertEqual(
            RescheduleRequest.objects.count(), 0, "запрос на перенос не появился"
        )
