"""Ограничение частоты для всего, что не вход. §13 ТЗ.

Механизм тот же, что у неудачных входов: на каждое действие пишем строку,
а лимит — это «сколько строк набралось за окно». Ничего умнее (счётчики в
памяти, отдельный кэш) не нужно: нагрузка тут — десятки строк в сутки, зато
лимит переживает перезапуск и виден в админке.

Почему отдельная таблица, а не LoginAttempt: там строки живут ровно до
успешного входа и чистятся по своему правилу, а здесь считаются действия,
которые все успешные. Складывать в одну таблицу два разных смысла —
верный способ однажды снять чужой лимит.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _

from core.choices import ActionKind


class ActionAttempt(models.Model):
    """Отметка «действие произошло вот тогда»."""

    kind = models.CharField(
        _("Действие"), max_length=20, choices=ActionKind.choices, db_index=True
    )
    key = models.CharField(
        _("Кого считаем"),
        max_length=254,
        help_text=_("Адрес посетителя, номер ученика или номер чата в Telegram"),
    )
    created_at = models.DateTimeField(_("Когда"), auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Отметка частоты")
        verbose_name_plural = _("Отметки частоты")
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["kind", "key", "created_at"], name="action_attempt_idx"
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.key} в {self.created_at:%d.%m.%Y %H:%M}"
