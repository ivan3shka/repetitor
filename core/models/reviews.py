"""Отзывы. Раздел 3 ТЗ."""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.choices import AuthorRole, Language, Role
from core.models.users import User


class Review(models.Model):
    """Отзыв ученика или его родителя. На сайт попадает после публикации."""

    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="reviews",
        limit_choices_to={"role": Role.STUDENT},
        verbose_name=_("Ученик"),
    )
    author_role = models.CharField(
        _("Кто пишет"),
        max_length=10,
        choices=AuthorRole.choices,
        default=AuthorRole.STUDENT,
    )
    rating = models.PositiveSmallIntegerField(
        _("Оценка"),
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text=_("1–5, на сайте не показывается"),
    )
    text = models.TextField(_("Текст"))
    language = models.CharField(
        _("Язык"), max_length=2, choices=Language.choices, default=Language.RU
    )
    is_anonymous = models.BooleanField(
        _("Анонимно"), default=False, help_text=_("Скрывает имя при публикации")
    )
    is_published = models.BooleanField(_("Опубликован"), default=False)
    display_signature = models.CharField(
        _("Подпись на сайте"),
        max_length=100,
        blank=True,
        help_text=_("Заполняет репетитор, например «Мама Ани, 9 класс»"),
    )
    created_at = models.DateTimeField(_("Создан"), auto_now_add=True)

    class Meta:
        verbose_name = _("Отзыв")
        verbose_name_plural = _("Отзывы")
        ordering = ["-created_at"]

    def __str__(self):
        mark = "опубликован" if self.is_published else "не опубликован"
        return f"Отзыв {self.student.full_name} ({self.rating}/5, {mark})"
