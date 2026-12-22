"""Сбои — репетитору в Telegram. §10 ТЗ.

Без этого о поломке узнают от ученика. Сюда попадают ошибки из логов (уровень
ERROR): падения страниц, ночных задач и наших собственных функций. Дальше они
идут обычной очередью уведомлений.
"""

import asyncio
import logging
import threading
import traceback

from django.conf import settings
from django.db import transaction

_state = threading.local()


def describe(message, error=None):
    """Строка для репетитора и подпись, по которой узнаём повтор.

    Текст самого исключения не берём: в нём бывают личные данные, а место в
    коде и тип ошибки говорят достаточно, чтобы найти её в логе.
    """
    message = " ".join(str(message).split())[:200]
    if error is None:
        return message, message
    frames = traceback.extract_tb(error.__traceback__)
    where = ""
    if frames:
        # Последняя строка нашего кода полезнее, чем строка внутри библиотеки.
        ours = [frame for frame in frames if "site-packages" not in frame.filename]
        frame = (ours or frames)[-1]
        where = f" ({frame.filename.rsplit('/app/', 1)[-1]}:{frame.lineno})"
    signature = f"{type(error).__name__}{where}"
    return f"{message}\n{signature}", signature


def notify_tutor(message, error=None):
    """Поставить сообщение о сбое в очередь."""
    if not settings.ERROR_ALERTS:
        return
    # Внутри функции: логи настраиваются раньше, чем загружаются модели.
    from core import services

    summary, signature = describe(message, error)
    # Своя точка сохранения: упадёт запись о сбое — чужая транзакция цела.
    with transaction.atomic():
        services.report_failure(summary, signature)


class TutorAlertHandler(logging.Handler):
    """Обработчик логов: каждая ошибка доходит до репетитора."""

    def emit(self, record):
        # Ошибка внутри самого сообщения об ошибке не должна зациклиться.
        if getattr(_state, "busy", False):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            # В цикле событий бота ходить в базу нельзя, там своя дорога:
            # bot/errors.py.
            return

        _state.busy = True
        try:
            notify_tutor(
                record.getMessage(), record.exc_info[1] if record.exc_info else None
            )
        except Exception:
            # База лежит — в консоль ошибка уже записана, больше ничего не сделать.
            self.handleError(record)
        finally:
            _state.busy = False
