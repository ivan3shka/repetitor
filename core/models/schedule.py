"""Расписание: серии, уроки, доступность, запросы на перенос. Раздел 3 ТЗ."""

from datetime import timedelta

from django.db import models
from django.utils.translation import gettext_lazy as _

from core.choices import (
    AvailabilityMode,
    Duration,
    ExceptionType,
    LessonStatus,
    Mode,
    RequestKind,
    RequestStatus,
    Role,
    Weekday,
)
from core.models.base import UtcDatetimeCheckMixin
from core.models.users import User

# Ученик — это User с ролью student. Ограничение только для выпадающих списков
# в админке, на уровне базы оно ничего не проверяет.
STUDENT_LIMIT = {"role": Role.STUDENT}


class LessonSeries(models.Model):
    """Регулярная договорённость: «каждый вторник в 17:00»."""

    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="lesson_series",
        limit_choices_to=STUDENT_LIMIT,
        verbose_name=_("Ученик"),
    )
    weekday = models.IntegerField(_("День недели"), choices=Weekday.choices)
    time_local = models.TimeField(
        _("Время"), help_text=_("В часовом поясе ученика, не в UTC")
    )
    duration_minutes = models.PositiveSmallIntegerField(
        _("Длительность"), choices=Duration.choices, default=Duration.SHORT
    )
    mode = models.CharField(
        _("Формат"), max_length=10, choices=Mode.choices, default=Mode.ONLINE
    )
    active_from = models.DateField(_("Действует с"))
    active_until = models.DateField(
        _("Действует по"), null=True, blank=True, help_text=_("Пусто — бессрочно")
    )
    is_active = models.BooleanField(_("Активна"), default=True)

    class Meta:
        verbose_name = _("Серия занятий")
        verbose_name_plural = _("Серии занятий")
        ordering = ["student", "weekday", "time_local"]

    def __str__(self):
        return (
            f"{self.student.full_name}: {self.get_weekday_display().lower()} "
            f"в {self.time_local:%H:%M}"
        )


class Lesson(UtcDatetimeCheckMixin, models.Model):
    """Один урок. Время всегда в UTC, ученику показываем в его поясе."""

    utc_datetime_fields = ("starts_at_utc",)

    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="lessons",
        limit_choices_to=STUDENT_LIMIT,
        verbose_name=_("Ученик"),
    )
    series = models.ForeignKey(
        LessonSeries,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lessons",
        verbose_name=_("Серия"),
        help_text=_("Пусто, если урок разовый"),
    )
    series_date = models.DateField(
        _("Плановая дата по серии"),
        null=True,
        blank=True,
        help_text=_(
            "Дата, на которую урок породила серия. По ней ночная генерация "
            "понимает, что этот день уже отработан, даже если урок потом "
            "перенесли или отменили."
        ),
    )
    starts_at_utc = models.DateTimeField(_("Начало (UTC)"))
    duration_minutes = models.PositiveSmallIntegerField(
        _("Длительность"), choices=Duration.choices, default=Duration.SHORT
    )
    mode = models.CharField(
        _("Формат"), max_length=10, choices=Mode.choices, default=Mode.ONLINE
    )
    location_override = models.CharField(
        _("Ссылка или адрес"),
        max_length=255,
        blank=True,
        help_text=_("Заполняется, только если отличается от профиля"),
    )
    status = models.CharField(
        _("Статус"),
        max_length=10,
        choices=LessonStatus.choices,
        default=LessonStatus.PLANNED,
    )
    cancelled_by = models.CharField(
        _("Кто отменил"), max_length=10, choices=Role.choices, blank=True
    )
    cancel_reason = models.TextField(_("Причина отмены"), blank=True)
    tutor_notes = models.TextField(
        _("Заметки после урока"), blank=True, help_text=_("Ученик их не видит")
    )
    created_at = models.DateTimeField(_("Создан"), auto_now_add=True)

    class Meta:
        verbose_name = _("Урок")
        verbose_name_plural = _("Уроки")
        ordering = ["starts_at_utc"]
        indexes = [
            models.Index(fields=["student", "starts_at_utc"], name="lesson_student_idx"),
            models.Index(fields=["status"], name="lesson_status_idx"),
            # Выборка свободных слотов смотрит на уроки всех учеников сразу.
            models.Index(fields=["starts_at_utc"], name="lesson_starts_idx"),
        ]
        constraints = [
            # Ночная генерация не должна плодить дубли: одна серия — один урок
            # на дату. Разовых уроков это не касается: у них series = null, а
            # Postgres считает любые два NULL различными, поэтому в уникальный
            # индекс такие строки попросту не конфликтуют между собой. Так и
            # задумано — разовых уроков в один день может быть сколько угодно.
            models.UniqueConstraint(
                fields=["series", "series_date"], name="lesson_unique_series_date"
            )
        ]

    def __str__(self):
        return f"{self.student.full_name} — {self.starts_at_utc:%d.%m.%Y %H:%M} UTC"

    @property
    def ends_at_utc(self):
        return self.starts_at_utc + timedelta(minutes=self.duration_minutes)


class Availability(models.Model):
    """Моё свободное окно в шаблоне недели."""

    weekday = models.IntegerField(_("День недели"), choices=Weekday.choices)
    time_from = models.TimeField(_("С"))
    time_to = models.TimeField(_("По"))
    mode = models.CharField(
        _("Формат"),
        max_length=10,
        choices=AvailabilityMode.choices,
        default=AvailabilityMode.ANY,
    )
    location = models.CharField(_("Место"), max_length=255, blank=True)
    buffer_before_minutes = models.PositiveSmallIntegerField(
        _("Буфер до, мин"), default=0
    )
    buffer_after_minutes = models.PositiveSmallIntegerField(
        _("Буфер после, мин"), default=0
    )

    class Meta:
        verbose_name = _("Окно доступности")
        verbose_name_plural = _("Окна доступности")
        ordering = ["weekday", "time_from"]

    def __str__(self):
        return (
            f"{self.get_weekday_display()} "
            f"{self.time_from:%H:%M}–{self.time_to:%H:%M}"
        )


class AvailabilityException(models.Model):
    """Отклонение от шаблона недели на конкретную дату."""

    date = models.DateField(_("Дата"))
    type = models.CharField(_("Тип"), max_length=10, choices=ExceptionType.choices)
    time_from = models.TimeField(
        _("С"), null=True, blank=True, help_text=_("Только для дополнительного окна")
    )
    time_to = models.TimeField(
        _("По"), null=True, blank=True, help_text=_("Только для дополнительного окна")
    )
    mode = models.CharField(
        _("Формат"),
        max_length=10,
        choices=AvailabilityMode.choices,
        default=AvailabilityMode.ANY,
    )
    location = models.CharField(_("Место"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("Исключение в доступности")
        verbose_name_plural = _("Исключения в доступности")
        ordering = ["date"]

    def __str__(self):
        return f"{self.date:%d.%m.%Y} — {self.get_type_display().lower()}"


class RescheduleRequest(UtcDatetimeCheckMixin, models.Model):
    """Запрос ученика на перенос или отмену урока."""

    utc_datetime_fields = ("requested_starts_at_utc", "resolved_at", "hold_until")

    lesson = models.ForeignKey(
        Lesson,
        on_delete=models.CASCADE,
        related_name="reschedule_requests",
        verbose_name=_("Урок"),
    )
    requested_starts_at_utc = models.DateTimeField(
        _("Новое начало (UTC)"),
        null=True,
        blank=True,
        help_text=_("Пусто, если это запрос на отмену"),
    )
    kind = models.CharField(
        _("Что просят"), max_length=10, choices=RequestKind.choices
    )
    student_comment = models.TextField(_("Комментарий ученика"), blank=True)
    status = models.CharField(
        _("Статус"),
        max_length=10,
        choices=RequestStatus.choices,
        default=RequestStatus.PENDING,
    )
    tutor_comment = models.TextField(_("Комментарий репетитора"), blank=True)
    created_at = models.DateTimeField(_("Создан"), auto_now_add=True)
    resolved_at = models.DateTimeField(_("Решён"), null=True, blank=True)
    hold_until = models.DateTimeField(
        _("Слот держится до"),
        null=True,
        blank=True,
        help_text=_("Пока время не вышло, слот не показывается другим"),
    )

    class Meta:
        verbose_name = _("Запрос на перенос")
        verbose_name_plural = _("Запросы на перенос")
        ordering = ["-created_at"]
        indexes = [
            # Очередь ожидающих и снятие протухших удержаний слотов.
            models.Index(fields=["status", "hold_until"], name="reschedule_status_idx"),
        ]

    def __str__(self):
        return (
            f"{self.get_kind_display()} урока "
            f"{self.lesson.starts_at_utc:%d.%m.%Y %H:%M} — "
            f"{self.get_status_display().lower()}"
        )
