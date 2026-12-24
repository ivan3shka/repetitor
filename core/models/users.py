"""Пользователи: репетитор, ученики, привязка Telegram. Раздел 3 ТЗ."""

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.choices import Language, Mode, Role, SchoolSystem
from core.models.base import UtcDatetimeCheckMixin


class UserManager(BaseUserManager):
    """Менеджер без username: пользователь заводится по email."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Нужен email — это логин")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("role", Role.STUDENT)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", Role.TUTOR)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("У суперпользователя is_staff должен быть True")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("У суперпользователя is_superuser должен быть True")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Логин по email. Имя одним полем — так пишут и в РФ, и в Аргентине."""

    # Поля AbstractUser, которые нам не нужны: логин — email, имя — full_name.
    username = None
    first_name = None
    last_name = None

    email = models.EmailField(_("Email"), unique=True)
    full_name = models.CharField(_("Имя"), max_length=200)
    role = models.CharField(
        _("Роль"), max_length=10, choices=Role.choices, default=Role.STUDENT
    )
    language = models.CharField(
        _("Язык"), max_length=2, choices=Language.choices, default=Language.RU
    )
    timezone = models.CharField(
        _("Часовой пояс"),
        max_length=64,
        default="UTC",
        help_text=_('Строкой, например "America/Argentina/Buenos_Aires"'),
    )
    timezone_detected = models.BooleanField(
        _("Пояс определён"),
        default=False,
        help_text=_(
            "Пока False, кабинет один раз спрашивает пояс у браузера. "
            "Дальше пояс меняется только вручную в профиле."
        ),
    )
    telegram_id = models.BigIntegerField(
        _("Telegram ID"), null=True, blank=True, unique=True
    )
    telegram_username = models.CharField(
        _("Telegram username"),
        max_length=64,
        blank=True,
        help_text=_("Только для отображения, входить по нему нельзя"),
    )
    must_change_password = models.BooleanField(
        _("Требуется смена пароля"),
        default=False,
        help_text=_("Ставится True после выдачи пароля репетитором"),
    )
    is_archived = models.BooleanField(_("В архиве"), default=False)
    created_at = models.DateTimeField(_("Создан"), auto_now_add=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    objects = UserManager()

    class Meta:
        verbose_name = _("Пользователь")
        verbose_name_plural = _("Пользователи")
        ordering = ["full_name"]

    def __str__(self):
        return f"{self.full_name} ({self.email})"

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        return self.full_name.split()[0] if self.full_name else self.email

    @property
    def is_tutor(self):
        return self.role == Role.TUTOR

    @property
    def is_student(self):
        return self.role == Role.STUDENT


class StudentProfile(models.Model):
    """Всё про ученика, что не нужно самому механизму входа."""

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="student_profile",
        verbose_name=_("Пользователь"),
    )
    grade = models.CharField(_("Класс или год обучения"), max_length=50, blank=True)
    school_system = models.CharField(
        _("Школьная система"),
        max_length=10,
        choices=SchoolSystem.choices,
        default=SchoolSystem.RU,
    )
    goal = models.TextField(
        _("Цель"), blank=True, help_text=_("ОГЭ, школьная программа, олимпиады…")
    )
    default_mode = models.CharField(
        _("Обычный формат"), max_length=10, choices=Mode.choices, default=Mode.ONLINE
    )
    meet_link = models.URLField(_("Ссылка на созвон"), blank=True)
    offline_note = models.CharField(_("Где занимаемся очно"), max_length=255, blank=True)
    my_notes = models.TextField(
        _("Заметки репетитора"), blank=True, help_text=_("Ученик их не видит")
    )
    lessons_done_count = models.PositiveIntegerField(
        _("Проведено уроков"),
        default=0,
        help_text=_("Счётчик для автопредложения оставить отзыв"),
    )

    class Meta:
        verbose_name = _("Профиль ученика")
        verbose_name_plural = _("Профили учеников")

    def __str__(self):
        return f"Профиль: {self.user.full_name}"


class TelegramLinkCode(UtcDatetimeCheckMixin, models.Model):
    """Одноразовый код для привязки Telegram. Живёт 15 минут."""

    utc_datetime_fields = ("expires_at", "used_at")

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="telegram_link_codes",
        verbose_name=_("Пользователь"),
    )
    code = models.CharField(_("Код"), max_length=8, db_index=True)
    expires_at = models.DateTimeField(_("Действует до"))
    used_at = models.DateTimeField(_("Использован"), null=True, blank=True)

    class Meta:
        verbose_name = _("Код привязки Telegram")
        verbose_name_plural = _("Коды привязки Telegram")
        ordering = ["-expires_at"]

    def __str__(self):
        return f"{self.code} для {self.user.full_name}"

    def is_valid(self):
        """Код годен, если ещё не использован и не просрочен."""
        return self.used_at is None and self.expires_at > timezone.now()


class LoginAttempt(models.Model):
    """Неудачная попытка входа. По ним считается ограничение частоты (§13 ТЗ).

    Пишем только неудачи: успешный вход свои записи удаляет, поэтому таблица
    сама остаётся маленькой, а посчитать попытки — это просто посчитать строки.

    Email храним не для проверки, а чтобы потом было видно, ломились в
    конкретного ученика или перебирали адреса подряд. Ограничение считается
    по IP, как и просили.
    """

    ip = models.GenericIPAddressField(_("IP"), db_index=True)
    email = models.CharField(
        _("Введённый email"),
        max_length=254,
        blank=True,
        help_text=_("Что вводили в форму. Существует такой адрес или нет — не важно"),
    )
    created_at = models.DateTimeField(_("Когда"), auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Неудачный вход")
        verbose_name_plural = _("Неудачные входы")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["ip", "created_at"], name="login_attempt_ip_idx"),
        ]

    def __str__(self):
        return f"{self.ip} → {self.email or '(пусто)'} в {self.created_at:%d.%m.%Y %H:%M}"
