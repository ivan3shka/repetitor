"""Заявки с лендинга. Раздел 4 ТЗ."""

from django.db import models
from django.utils.translation import gettext_lazy as _

from core.choices import ContactType, Language, PreferredMode


class Lead(models.Model):
    """Заявка с формы на сайте. Сохраняется в базу и уходит в Telegram."""

    name = models.CharField(_("Имя"), max_length=200)
    contact = models.CharField(
        _("Контакт"), max_length=200, help_text=_("Ник, номер или почта")
    )
    contact_type = models.CharField(
        _("Способ связи"),
        max_length=10,
        choices=ContactType.choices,
        default=ContactType.TELEGRAM,
    )
    grade = models.CharField(_("Класс или год обучения"), max_length=50, blank=True)
    goal = models.TextField(_("Цель"), blank=True)
    direction = models.ForeignKey(
        "core.Direction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leads",
        verbose_name=_("Направление"),
    )
    preferred_mode = models.CharField(
        _("Желаемый формат"),
        max_length=10,
        choices=PreferredMode.choices,
        default=PreferredMode.ANY,
    )
    language = models.CharField(
        _("Язык заявки"), max_length=2, choices=Language.choices, default=Language.RU
    )
    consent = models.BooleanField(
        _("Согласие на обработку данных"),
        default=False,
        help_text=_("Галочка в форме, без неё заявку не принимаем"),
    )
    created_at = models.DateTimeField(_("Получена"), auto_now_add=True)
    is_processed = models.BooleanField(_("Обработана"), default=False)

    class Meta:
        verbose_name = _("Заявка")
        verbose_name_plural = _("Заявки")
        ordering = ["-created_at"]
        indexes = [
            # Первый экран админки — необработанные заявки, свежие сверху.
            models.Index(fields=["is_processed", "-created_at"], name="lead_inbox_idx"),
        ]

    def __str__(self):
        return f"{self.name} — {self.get_contact_type_display()} {self.contact}"
