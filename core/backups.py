"""Доставка бэкапов репетитору в Telegram. §2 ТЗ.

Копии делает и шифрует контейнер backup (deploy/backup/backup.sh), а сюда они
приходят готовыми: файлы для отправки лежат в папке outbox. Разделено так
потому, что дамп должен делать pg_dump той же версии, что и база, а кому
писать, знает только приложение.

Мимо очереди уведомлений — нарочно: она хранит тексты, а не файлы. Дубля не
будет: отправленный файл из outbox удаляется. Сама копия лежит в соседней
папке, здесь её вторая ссылка.
"""

import time
from pathlib import Path

from django.conf import settings

from core import services, telegram

# Дамп делается раз в сутки. Два часа сверху — на его работу и повторы.
FRESH_FOR = 26 * 60 * 60


def _tutor_chat():
    tutor = services.get_tutor()
    return tutor.telegram_id if tutor else None


def deliver():
    """Отправить всё из outbox. Возвращает пару (сколько ушло, ошибки).

    Не ушло — файл остаётся, следующий запуск через десять минут повторит.
    """
    if not settings.BACKUP_DIR:
        return 0, []
    # Файлы с точкой в начале ещё дописываются.
    files = sorted(
        path
        for path in Path(settings.BACKUP_DIR, "outbox").glob("*")
        if path.is_file() and not path.name.startswith(".")
    )
    if not files:
        return 0, []
    chat = _tutor_chat()
    if chat is None:
        return 0, ["репетитор не привязал Telegram, копии остаются на сервере"]

    sent, errors = 0, []
    for path in files:
        error = telegram.send_document(chat, path, caption="Бэкап, зашифрован")
        if error:
            errors.append(f"{path.name}: {error}")
            continue
        path.unlink()
        sent += 1
    return sent, errors


def is_fresh():
    """Есть ли дамп базы за последние сутки."""
    dumps = Path(settings.BACKUP_DIR, "daily").glob("db-*.gpg")
    return any(time.time() - path.stat().st_mtime < FRESH_FOR for path in dumps)


def warn_if_stale():
    """Написать репетитору, если бэкапы встали. Возвращает текст или None.

    Сломанный бэкап молчит, и узнают о нём в день, когда он понадобился.
    """
    if not settings.BACKUP_DIR or is_fresh():
        return None
    text = (
        "Внимание: за последние сутки бэкап базы не сделан. "
        "Посмотрите на сервере: docker compose logs backup"
    )
    chat = _tutor_chat()
    if chat is not None:
        telegram.send_message(chat, text)
    return text
