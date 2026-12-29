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
    US = "us", _("Школа в США")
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
    SHORT = 45, _("45 минут")
    LONG = 90, _("90 минут")
    # Только у договорённостей, заведённых раньше. Для новых не предлагаем.
    OLD_HOUR = 60, _("60 минут")

    @classmethod
    def offered(cls, current=None):
        """Что предлагать в форме. Прежние 60 минут — только там, где они уже стоят.

        Без этого браузер молча подставил бы в старую серию первую длительность
        из списка, и правка времени заодно укоротила бы занятия.
        """
        return [
            choice
            for choice in cls.choices
            if choice[0] != cls.OLD_HOUR or current == cls.OLD_HOUR
        ]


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
    VK = "vk", _("ВКонтакте")
    EMAIL = "email", _("Email")


class Currency(models.TextChoices):
    """В чём показываем цену направления."""

    USD = "USD", "USD"
    RUB = "RUB", "₽"


class PreferredMode(models.TextChoices):
    ONLINE = "online", _("Онлайн")
    OFFLINE = "offline", _("Очно")
    ANY = "any", _("Не важно")


class NotificationKind(models.TextChoices):
    """События из таблицы §10 ТЗ. Строки хранятся в базе — их не переименовываем."""

    # Ученику
    LESSON_TOMORROW = "lesson_tomorrow", _("Напоминание об уроке за сутки")
    LESSON_SOON = "lesson_soon", _("Напоминание об уроке за час")
    HOMEWORK_DUE = "homework_due", _("Домашка не сдана")
    HOMEWORK_CHECKED = "homework_checked", _("Домашка проверена")
    RESCHEDULE_RESOLVED = "reschedule_resolved", _("Решение по переносу")
    LESSON_CANCELLED = "lesson_cancelled", _("Урок отменён репетитором")
    LESSON_MOVED = "lesson_moved", _("Урок перенесён репетитором")
    SCHEDULE_CHANGED = "schedule_changed", _("Расписание изменилось")
    THREAD_REPLY = "thread_reply", _("Ответ в ленте")
    REVIEW_INVITE = "review_invite", _("Предложение оставить отзыв")
    TELEGRAM_LOST = "telegram_lost", _("Telegram отключился")
    TELEGRAM_LINKED = "telegram_linked", _("Telegram подключён")

    # Репетитору
    NEW_LEAD = "new_lead", _("Заявка с сайта")
    RESCHEDULE_REQUEST = "reschedule_request", _("Запрос на перенос или отмену")
    NEW_MESSAGE = "new_message", _("Работа или вопрос от ученика")
    NEW_REVIEW = "new_review", _("Новый отзыв")
    DAILY_DIGEST = "daily_digest", _("Сводка на день")
    SITE_ERROR = "site_error", _("Сбой на сайте")
    SCHEDULE_OVERLAP = "schedule_overlap", _("Уроки накладываются")


class NotificationStatus(models.TextChoices):
    """Что с уведомлением стало. Из очереди уходит всё, кроме pending."""

    PENDING = "pending", _("В очереди")
    SENT = "sent", _("Отправлено в Telegram")
    CABINET = "cabinet", _("Показано плашкой в кабинете")
    FAILED = "failed", _("Не отправлено, уже не нужно")


class ActionKind(models.TextChoices):
    """Что именно считаем при ограничении частоты. §13 ТЗ.

    Строки лежат в базе — переименовывать их нельзя, иначе старые отметки
    перестанут находиться и лимит на время откроется.
    """

    LEAD = "lead", _("Заявка с лендинга")
    REVIEW = "review", _("Отзыв")
    MESSAGE = "message", _("Сообщение в ленту")
    TELEGRAM_CODE = "telegram_code", _("Неверный код привязки")
    PASSWORD_CHECK = "password_check", _("Неверный пароль в профиле")
    LOGIN_DEVICE = "login_device", _("Неудачный вход со знакомого устройства")
    LESSON_CHANGE = "lesson_change", _("Отмена или перенос урока")
    UPLOAD = "upload", _("Присланный файл")


class CredentialSection(models.TextChoices):
    """Под каким заголовком стоит строка в «Обо мне». Порядок здесь — порядок на сайте."""

    EXPERIENCE = "experience", _("Опыт")
    EDUCATION = "education", _("Образование")
