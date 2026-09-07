"""Вся бизнес-логика проекта.

Вьюхи сайта и хендлеры бота только зовут функции отсюда и ничего не решают
сами — иначе логика разъедется между двумя интерфейсами.
"""

import logging

from django.db import transaction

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
