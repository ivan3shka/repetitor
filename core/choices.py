"""Общие перечисления. Одно место на весь проект: и сайт, и бот берут отсюда."""

from django.db import models
from django.utils.translation import gettext_lazy as _


class Role(models.TextChoices):
    TUTOR = "tutor", _("Репетитор")
    STUDENT = "student", _("Ученик")


class Language(models.TextChoices):
    RU = "ru", _("Русский")
    ES = "es", _("Испанский")


class SchoolSystem(models.TextChoices):
    RU = "ru", _("Российская школа")
    AR = "ar", _("Аргентинская школа")
    OTHER = "other", _("Другая")


class Mode(models.TextChoices):
    """Формат занятия."""

    ONLINE = "online", _("Онлайн")
    OFFLINE = "offline", _("Очно")


class AvailabilityMode(models.TextChoices):
    """То же самое плюс «любой» — окно доступности может подходить обоим форматам."""

    ONLINE = "online", _("Онлайн")
    OFFLINE = "offline", _("Очно")
    ANY = "any", _("Любой")


class Weekday(models.IntegerChoices):
    MONDAY = 0, _("Понедельник")
    TUESDAY = 1, _("Вторник")
    WEDNESDAY = 2, _("Среда")
    THURSDAY = 3, _("Четверг")
    FRIDAY = 4, _("Пятница")
    SATURDAY = 5, _("Суббота")
    SUNDAY = 6, _("Воскресенье")


class Duration(models.IntegerChoices):
    SHORT = 60, _("60 минут")
    LONG = 90, _("90 минут")


class LessonStatus(models.TextChoices):
    PLANNED = "planned", _("Запланирован")
    DONE = "done", _("Проведён")
    CANCELLED = "cancelled", _("Отменён")
    MOVED = "moved", _("Перенесён")


class ExceptionType(models.TextChoices):
    CLOSED = "closed", _("Не работаю")
    EXTRA = "extra", _("Дополнительное окно")


class RequestKind(models.TextChoices):
    MOVE = "move", _("Перенос")
    CANCEL = "cancel", _("Отмена")


class RequestStatus(models.TextChoices):
    PENDING = "pending", _("Ожидает решения")
    APPROVED = "approved", _("Подтверждён")
    REJECTED = "rejected", _("Отклонён")


class AuthorRole(models.TextChoices):
    STUDENT = "student", _("Ученик")
    PARENT = "parent", _("Родитель")


class ContactType(models.TextChoices):
    TELEGRAM = "telegram", _("Telegram")
    WHATSAPP = "whatsapp", _("WhatsApp")
    EMAIL = "email", _("Email")


class PreferredMode(models.TextChoices):
    ONLINE = "online", _("Онлайн")
    OFFLINE = "offline", _("Очно")
    ANY = "any", _("Не важно")
