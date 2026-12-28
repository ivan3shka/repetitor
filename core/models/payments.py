"""Абонементы: сколько занятий ученик оплатил. Раздел 17 ТЗ."""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.models.schedule import STUDENT_LIMIT
from core.models.users import User

MAX_SUBSCRIPTION_LESSONS = 200


class Subscription(models.Model):
    """Одна оплата: столько-то занятий, начиная с такой-то даты.

    Сколько прошло и сколько осталось, здесь не храним: это каждый раз
    считается по самим урокам (services.subscription_balance). Число в базе
    разошлось бы с расписанием после первой же исправленной отметки.
    """

    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="subscriptions",
        limit_choices_to=STUDENT_LIMIT,
        verbose_name=_("Ученик"),
    )
    lessons = models.PositiveSmallIntegerField(
        _("Оплачено занятий"),
        validators=[
            MinValueValidator(1),
            MaxValueValidator(MAX_SUBSCRIPTION_LESSONS),
        ],
    )
    starts_on = models.DateField(
        _("Считать уроки с"), help_text=_("Дата в календаре репетитора")
    )
    next_payment_on = models.DateField(_("Следующая оплата"), null=True, blank=True)
    created_at = models.DateTimeField(_("Создан"), auto_now_add=True)

    class Meta:
        verbose_name = _("Абонемент")
        verbose_name_plural = _("Абонементы")
        ordering = ["student", "starts_on"]
        constraints = [
            # Двойное нажатие «Сохранить» не должно подарить второй абонемент.
            models.UniqueConstraint(
                fields=["student", "starts_on"], name="subscription_unique_start"
            ),
            models.CheckConstraint(
                condition=models.Q(lessons__gte=1), name="subscription_has_lessons"
            ),
        ]

    def __str__(self):
        return f"{self.student.full_name}: {self.lessons} с {self.starts_on:%d.%m.%Y}"
