"""Вся бизнес-логика проекта.

Вьюхи сайта и хендлеры бота только зовут функции отсюда и ничего не решают
сами — иначе логика разъедется между двумя интерфейсами.
"""

import logging
from datetime import timedelta
from zoneinfo import available_timezones

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import get_random_string

from core.models import Lead, LoginAttempt

logger = logging.getLogger(__name__)


@transaction.atomic
def create_lead(**fields):
    """Принять заявку с сайта: сохранить и позвать репетитора.

    Возвращает сохранённый Lead.
    """
    lead = Lead.objects.create(**fields)
    notify_tutor_about_lead(lead)
    return lead


def notify_tutor_about_lead(lead):
    """Сообщить репетитору о новой заявке.

    ЗАГЛУШКА. Настоящая отправка в Telegram появится на шаге 7 вместе с
    очередью уведомлений — по ТЗ слать напрямую из вьюхи нельзя, иначе при
    лежащем боте заявка потеряется молча. Пока просто пишем в лог, чтобы
    в разработке было видно, что событие дошло.
    """
    logger.info(
        "Новая заявка #%s: %s, %s %s",
        lead.pk,
        lead.name,
        lead.get_contact_type_display(),
        lead.contact,
    )


# --- Аккаунты: пароли и часовой пояс. §3 и §13 ТЗ ---------------------------

# Без похожих друг на друга символов: пароль репетитор диктует или пересылает
# в мессенджере, и «l» вместо «1» стоит потерянного вечера.
PASSWORD_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PASSWORD_LENGTH = 12


def generate_password():
    """Случайный пароль для выдачи ученику."""
    return get_random_string(PASSWORD_LENGTH, PASSWORD_ALPHABET)


def issue_password(user):
    """Выдать пользователю новый пароль и потребовать сменить его при входе.

    Возвращает пароль открытым текстом — единственный момент, когда его вообще
    можно увидеть. В базе лежит только хеш, показать пароль повторно нельзя.
    """
    raw_password = generate_password()
    user.set_password(raw_password)
    user.must_change_password = True
    user.save()
    return raw_password


def mark_password_changed(user):
    """Снять требование сменить пароль. Зовётся после успешной смены."""
    if user.must_change_password:
        user.must_change_password = False
        user.save(update_fields=["must_change_password"])


def remember_timezone(user, tz_name):
    """Запомнить пояс, определённый браузером при первом входе.

    Второй раз не срабатывает: дальше пояс меняется только руками в профиле,
    иначе поездка в отпуск переписала бы расписание ученика.
    Возвращает True, если пояс записан.
    """
    if user.timezone_detected:
        return False
    if tz_name not in available_timezones():
        logger.warning("Браузер прислал неизвестный пояс %r", tz_name)
        return False
    user.timezone = tz_name
    user.timezone_detected = True
    user.save(update_fields=["timezone", "timezone_detected"])
    return True


# --- Ограничение частоты входа. §13 ТЗ --------------------------------------

# Пять неудач с одного адреса за пятнадцать минут — дальше отказ.
# Держим числа здесь, а не в настройках: это правило, а не конфигурация.
LOGIN_ATTEMPT_LIMIT = 5
LOGIN_ATTEMPT_WINDOW = timedelta(minutes=15)


def failed_login_count(ip):
    """Сколько неудач с этого адреса внутри окна."""
    since = timezone.now() - LOGIN_ATTEMPT_WINDOW
    return LoginAttempt.objects.filter(ip=ip, created_at__gte=since).count()


def is_login_blocked(ip):
    return failed_login_count(ip) >= LOGIN_ATTEMPT_LIMIT


def login_block_seconds_left(ip):
    """Через сколько секунд с этого адреса можно будет попробовать снова.

    Отсчёт идёт от самой старой попытки внутри окна: как только она выпадет
    из пятнадцати минут, счётчик станет меньше пяти и замок откроется сам.
    """
    since = timezone.now() - LOGIN_ATTEMPT_WINDOW
    oldest = (
        LoginAttempt.objects.filter(ip=ip, created_at__gte=since)
        .order_by("created_at")
        .first()
    )
    if oldest is None:
        return 0
    left = (oldest.created_at + LOGIN_ATTEMPT_WINDOW) - timezone.now()
    return max(0, int(left.total_seconds()))


def register_failed_login(ip, email=""):
    """Записать неудачную попытку.

    Попытки, которые уже отбиты замком, не записываем: иначе тот, кто долбится
    в дверь, продлевал бы себе блокировку бесконечно, а нам нужно, чтобы через
    пятнадцать минут тишины она снялась сама.
    """
    if is_login_blocked(ip):
        return None
    return LoginAttempt.objects.create(ip=ip, email=email[:254])


def reset_login_attempts(ip):
    """Успешный вход обнуляет счётчик этого адреса."""
    LoginAttempt.objects.filter(ip=ip).delete()


def purge_login_attempts(older_than):
    """Удалить попытки старше указанного срока. Зовётся командой по крону.

    Возвращает количество удалённых записей.
    """
    deleted, _details = LoginAttempt.objects.filter(
        created_at__lt=timezone.now() - older_than
    ).delete()
    return deleted


# --- Язык интерфейса --------------------------------------------------------


def is_supported_language(language):
    return any(code == language for code, _name in settings.LANGUAGES)


def set_language(user, language):
    """Запомнить выбранный язык в профиле.

    Единственное место, где меняется User.language: и переключатель в шапке,
    и поле в профиле зовут эту функцию. Возвращает True, если язык записан.
    """
    if not is_supported_language(language):
        return False
    if user.language != language:
        user.language = language
        user.save(update_fields=["language"])
    return True
