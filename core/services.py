"""Вся бизнес-логика проекта.

Вьюхи сайта и хендлеры бота только зовут функции отсюда и ничего не решают
сами — иначе логика разъедется между двумя интерфейсами.
"""

import logging
from zoneinfo import available_timezones

from django.db import transaction
from django.utils.crypto import get_random_string

from core.models import Lead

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
