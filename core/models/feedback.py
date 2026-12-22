"""Домашние задания, файлы и лента обратной связи. Раздел 3 ТЗ."""

from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.choices import Role
from core.models.base import UtcDatetimeCheckMixin
from core.models.schedule import Lesson
from core.models.users import User


class Attachment(models.Model):
    """Файл, привязанный к чему угодно: к домашке, к сообщению, к уроку."""

    content_type = models.ForeignKey(
        ContentType, on_delete=models.CASCADE, verbose_name=_("Тип объекта")
    )
    object_id = models.PositiveBigIntegerField(_("ID объекта"))
    content_object = GenericForeignKey("content_type", "object_id")

    file = models.FileField(_("Файл"), upload_to="attachments/%Y/%m/")
    original_name = models.CharField(_("Исходное имя"), max_length=255)
    mime = models.CharField(_("MIME-тип"), max_length=100, blank=True)
    size = models.PositiveIntegerField(_("Размер, байт"), default=0)
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="uploaded_attachments",
        verbose_name=_("Кто загрузил"),
    )
    created_at = models.DateTimeField(_("Загружен"), auto_now_add=True)

    class Meta:
        verbose_name = _("Файл")
        verbose_name_plural = _("Файлы")
        ordering = ["created_at"]
        indexes = [
            models.Index(
                fields=["content_type", "object_id"], name="attachment_object_idx"
            ),
        ]

    def __str__(self):
        return self.original_name or str(self.file)


class Homework(UtcDatetimeCheckMixin, models.Model):
    """Задание к конкретному уроку."""

    utc_datetime_fields = ("due_at_utc",)

    lesson = models.ForeignKey(
        Lesson,
        on_delete=models.CASCADE,
        related_name="homeworks",
        verbose_name=_("Урок"),
    )
    text = models.TextField(
        _("Задание"), blank=True, help_text=_("Может быть пустым, если всё в файлах")
    )
    due_at_utc = models.DateTimeField(_("Срок сдачи (UTC)"))
    created_at = models.DateTimeField(_("Создано"), auto_now_add=True)

    attachments = GenericRelation(Attachment)

    class Meta:
        verbose_name = _("Домашнее задание")
        verbose_name_plural = _("Домашние задания")
        ordering = ["-due_at_utc"]

    def __str__(self):
        return (
            f"ДЗ к уроку {self.lesson.starts_at_utc:%d.%m.%Y} "
            f"({self.lesson.student.full_name})"
        )


class Thread(UtcDatetimeCheckMixin, models.Model):
    """Одна лента обратной связи на ученика — как переписка в мессенджере."""

    utc_datetime_fields = ("last_message_at",)

    student = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="thread",
        verbose_name=_("Ученик"),
    )
    last_message_at = models.DateTimeField(
        _("Последнее сообщение"), null=True, blank=True
    )
    unread_for_tutor = models.PositiveIntegerField(
        _("Непрочитано репетитором"), default=0
    )
    unread_for_student = models.PositiveIntegerField(
        _("Непрочитано учеником"), default=0
    )

    class Meta:
        verbose_name = _("Лента обратной связи")
        verbose_name_plural = _("Ленты обратной связи")
        ordering = ["-last_message_at"]

    def __str__(self):
        return f"Лента: {self.student.full_name}"


class BotDraft(models.Model):
    """Что ученик прислал боту и ещё не отправил репетитору.

    Лежит в базе, а не в памяти бота: перезапуск раньше терял работу, которую
    ученик считал сданной. Живёт минуты, после отправки удаляется.
    """

    student = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="bot_draft",
        verbose_name=_("Ученик"),
    )
    texts = models.JSONField(_("Тексты по порядку"), default=list, blank=True)
    homework = models.ForeignKey(
        Homework,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("К домашке"),
    )
    created_at = models.DateTimeField(_("Начат"), auto_now_add=True)

    attachments = GenericRelation(Attachment)

    class Meta:
        verbose_name = _("Черновик в боте")
        verbose_name_plural = _("Черновики в боте")

    def __str__(self):
        return f"Черновик: {self.student.full_name}"


class Message(UtcDatetimeCheckMixin, models.Model):
    """Сообщение в ленте. Приходит и с сайта, и из бота — лента одна."""

    utc_datetime_fields = ("read_at",)

    thread = models.ForeignKey(
        Thread,
        on_delete=models.CASCADE,
        related_name="messages",
        verbose_name=_("Лента"),
    )
    author = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="messages",
        verbose_name=_("Автор"),
    )
    text = models.TextField(_("Текст"), blank=True)
    homework = models.ForeignKey(
        Homework,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="messages",
        verbose_name=_("К домашке"),
        help_text=_("Пусто, если это просто вопрос"),
    )
    is_submission = models.BooleanField(
        _("Это сдача ДЗ"),
        default=False,
        help_text=_("Отличает сданную работу от обычного вопроса"),
    )
    created_at = models.DateTimeField(_("Отправлено"), auto_now_add=True)
    read_at = models.DateTimeField(_("Прочитано"), null=True, blank=True)

    attachments = GenericRelation(Attachment)

    class Meta:
        verbose_name = _("Сообщение")
        verbose_name_plural = _("Сообщения")
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["thread", "created_at"], name="message_thread_idx"),
        ]

    def __str__(self):
        who = "репетитор" if self.author.role == Role.TUTOR else "ученик"
        preview = (self.text or "файл")[:40]
        return f"{who}: {preview}"
