"""Настройка логов: ошибки должны быть видны в логах контейнера.

Проверяем не текст сообщения, а саму цепочку обработчиков: запись уровня
ERROR обязана дойти до потока, который docker собирает в свой лог. При
стандартной настройке Django этого не происходит — консольный обработчик
включён фильтром require_debug_true, а в проде DEBUG=False.
"""

import logging
from io import StringIO

from django.test import SimpleTestCase


class LoggingConfigTests(SimpleTestCase):
    def capture(self, logger_name):
        """Подменить поток у всех консольных обработчиков цепочки логгера.

        Идём вверх по родителям ровно так, как это делает logging: пока
        логгер разрешает propagate. Возвращаем буферы, в которые теперь
        пишут эти обработчики.
        """
        buffers = []
        logger = logging.getLogger(logger_name)
        while logger:
            for handler in logger.handlers:
                if isinstance(handler, logging.StreamHandler):
                    buffer = StringIO()
                    self.addCleanup(setattr, handler, "stream", handler.stream)
                    handler.stream = buffer
                    buffers.append(buffer)
            logger = logger.parent if logger.propagate else None
        return buffers

    def written(self, buffers):
        return "".join(buffer.getvalue() for buffer in buffers)

    def test_трейсбек_пятисотки_попадает_в_консоль(self):
        """django.request — им Django пишет необработанные исключения вьюх."""
        buffers = self.capture("django.request")
        self.assertTrue(buffers, "у django.request нет консольного обработчика")

        try:
            raise ZeroDivisionError("деление на ноль во вьюхе")
        except ZeroDivisionError:
            logging.getLogger("django.request").error(
                "Internal Server Error: /ru/cabinet/", exc_info=True
            )

        written = self.written(buffers)
        self.assertIn("Internal Server Error: /ru/cabinet/", written)
        self.assertIn(
            "ZeroDivisionError",
            written,
            "без трейсбека ошибку не отладить — ради него всё и затевалось",
        )

    def test_предупреждения_сервисов_попадают_в_консоль(self):
        """core.* и bot.* пишут через корневой логгер: он тоже должен быть слышен."""
        buffers = self.capture("core.services")
        self.assertTrue(buffers, "у core.services нет консольного обработчика")

        logging.getLogger("core.services").warning("уведомление не ушло")

        self.assertIn("уведомление не ушло", self.written(buffers))
