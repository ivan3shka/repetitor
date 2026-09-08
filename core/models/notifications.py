"""Очередь уведомлений. Раздел 10 ТЗ."""

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.choices import NotificationKind, NotificationStatus
from core.models.base import UtcDatetimeCheckMixin
from core.models.users import User


class Notification(UtcDatetimeCheckMixin, models.Model):
    """Одно событие для одного человека.

    Отправлять напрямую из вьюхи или из хендлера бота нельзя: пока бот лежит,
    сообщение потеряется молча. Поэтому событие сначала ложится сюда, а
    задача раз в пять минут разбирает очередь и помечает отправленное (§10 ТЗ).

    Текст готовится в момент события, а не в момент отправки. Так уведомление
    ни от чего больше не зависит: к моменту разбора очереди урок могут
    перенести, домашку — удалить, и восстанавливать по ссылкам было бы нечего.
    Заодно текст сразу написан на языке получателя и в его поясе.
    """

    utc_datetime_fields = ("send_after", "sent_at", "seen_at")

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name=_("Кому"),
    )
    kind = models.CharField(
        _("Событие"), max_length=32, choices=NotificationKind.choices
    )
    key = models.CharField(
        _("Ключ"),
        max_length=100,
        unique=True,
        help_text=_(
            "Защита от дублей: одно событие — один ключ. Повторная постановка "
            "в очередь с тем же ключом ничего не делает."
        ),
    )
    text = models.TextField(_("Текст"))
    link = models.CharField(
        _("Ссылка в кабинете"),
        max_length=200,
        blank=True,
        help_text=_("Куда ведёт плашка. Пусто — плашка без ссылки"),
    )
    status = models.CharField(
        _("Статус"),
        max_length=10,
        choices=NotificationStatus.choices,
        default=NotificationStatus.PENDING,
    )
    attempts = models.PositiveSmallIntegerField(
        _("Попыток отправки"),
        default=0,
        help_text=_("Растёт на каждой попытке. Кончились — статус «не отправлено»"),
    )
    last_error = models.TextField(_("Последняя ошибка"), blank=True)
    send_after = models.DateTimeField(
        _("Не раньше (UTC)"),
        default=timezone.now,
        help_text=_("Раньше этого момента уведомление из очереди не берут"),
    )
    created_at = models.DateTimeField(_("Создано"), auto_now_add=True)
    sent_at = models.DateTimeField(_("Отправлено"), null=True, blank=True)
    seen_at = models.DateTimeField(
        _("Плашку увидели"),
        null=True,
        blank=True,
        help_text=_("Только для тех, у кого нет Telegram: когда показали в кабинете"),
    )

    class Meta:
        verbose_name = _("Уведомление")
        verbose_name_plural = _("Уведомления")
        ordering = ["-created_at"]
        indexes = [
            # Главный запрос очереди: что пора отправлять.
            models.Index(fields=["status", "send_after"], name="notification_queue_idx"),
            # Плашки в кабинете: свои непоказанные.
            models.Index(fields=["user", "status"], name="notification_user_idx"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} → {self.user.full_name}"
