"""Бот и перезапуск базы. §15 ТЗ.

Проверяем то, что раньше лечилось только перезапуском контейнера: Postgres
перезапустили, соединение у бота стало мёртвым, а следующий апдейт всё равно
должен обработаться.

Тесты здесь наследуют TransactionTestCase, а не наш обычный TestCase, и
иначе не могут: TestCase заворачивает каждый тест в транзакцию, а внутри
открытой транзакции соединение не закрывают вовсе — ни Django, ни мы. Чтобы
рвать соединение по-настоящему, транзакции быть не должно.
"""

from asgiref.sync import async_to_sync, sync_to_async
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.utils import translation

from bot import menu
from bot.db import DatabaseMiddleware, release_connections
from core.choices import Language
from core.models import User
from core.tests.factories import make_student, make_tutor
from core.tests.telegram import FakeBot, message_update, shared_dispatcher

STUDENT_CHAT = 100
TUTOR_CHAT = 200
BUENOS_AIRES = "America/Argentina/Buenos_Aires"


def break_connection():
    """Оборвать соединение так, как это делает перезапуск Postgres.

    Закрываем сокет мимо Django: его обёртка продолжает считать соединение
    живым — ровно то состояние, в котором бот и застревал.
    """
    if connection.connection is not None:
        connection.connection.close()


class BotSurvivesDatabaseRestartTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        translation.activate("ru")
        self.addCleanup(translation.activate, "ru")
        self.dispatcher = shared_dispatcher()
        self.bot = FakeBot()
        self.tutor = make_tutor(telegram_id=TUTOR_CHAT)
        self.student = make_student(
            telegram_id=STUDENT_CHAT, timezone=BUENOS_AIRES, language=Language.RU
        )

    def press_schedule(self):
        """Нажать «Моё расписание» — обычный апдейт, которому нужна база."""
        with translation.override(Language.RU):
            update = message_update(
                text=menu.label(menu.SCHEDULE),
                telegram_id=STUDENT_CHAT,
                chat_id=STUDENT_CHAT,
            )
        return async_to_sync(self.dispatcher.feed_update)(self.bot, update)

    def test_апдейт_после_разрыва_соединения_обрабатывается(self):
        """Главный случай: до правки бот отвечал молчанием до перезапуска."""
        self.press_schedule()
        self.assertTrue(self.bot.texts, "бот не ответил ещё до разрыва соединения")
        before = len(self.bot.texts)

        break_connection()
        self.press_schedule()

        self.assertGreater(
            len(self.bot.texts),
            before,
            "после разрыва соединения бот промолчал — значит, апдейт упал",
        )

    def test_мидлварь_чинит_соединение_до_хендлера(self):
        """Хендлер должен получить рабочее соединение, а не ловить ошибку сам."""
        seen = []

        async def handler(event, data):
            seen.append(await sync_to_async(User.objects.count)())

        middleware = DatabaseMiddleware()
        update = message_update(text="привет")

        async_to_sync(middleware)(handler, update, {})
        break_connection()
        async_to_sync(middleware)(handler, update, {})

        self.assertEqual(len(seen), 2, "второй вызов не дошёл до базы")


class ReleaseConnectionsTests(TransactionTestCase):
    """Мимо открытой транзакции проходим, не трогая её."""

    def test_соединение_в_транзакции_не_закрывается(self):
        with transaction.atomic():
            User.objects.count()
            release_connections()
            self.assertFalse(
                connection.closed_in_transaction,
                "закрыли соединение с открытой транзакцией — она испорчена",
            )
            # Транзакция цела, работать можно дальше.
            User.objects.count()
