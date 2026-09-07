"""Формы сайта: заявка с лендинга, вход, профиль, заведение ученика."""

from math import ceil
from zoneinfo import available_timezones

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth.forms import UserChangeForm as DjangoUserChangeForm
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from core import services
from core.ip import client_ip
from core.models import Lead, User

# Одинаковое оформление полей: белый фон, обводка, при фокусе рамка потолще.
INPUT_CLASSES = (
    "w-full rounded-ctl border border-grid bg-surface px-3 py-2 text-base "
    "text-ink placeholder:text-ink-soft focus:border-ink focus:outline-none "
    "focus:ring-0 focus:border-2"
)


class LeadForm(forms.ModelForm):
    """Заявка с лендинга. Язык подставляет вьюха, его в форме нет."""

    class Meta:
        model = Lead
        fields = [
            "name",
            "contact_type",
            "contact",
            "grade",
            "goal",
            "preferred_mode",
            "consent",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": INPUT_CLASSES}),
            "contact_type": forms.Select(attrs={"class": INPUT_CLASSES}),
            "contact": forms.TextInput(attrs={"class": INPUT_CLASSES}),
            "grade": forms.TextInput(attrs={"class": INPUT_CLASSES}),
            "goal": forms.Textarea(attrs={"class": INPUT_CLASSES, "rows": 3}),
            "preferred_mode": forms.Select(attrs={"class": INPUT_CLASSES}),
            "consent": forms.CheckboxInput(
                attrs={"class": "mt-1 h-4 w-4 accent-ink"}
            ),
        }
        labels = {
            "name": _("Как вас зовут"),
            "contact_type": _("Где удобнее связаться"),
            "contact": _("Контакт"),
            "grade": _("Класс или год обучения"),
            "goal": _("Что хочется подтянуть"),
            "preferred_mode": _("Формат занятий"),
            "consent": _("Согласен на обработку персональных данных"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Без галочки согласия заявку принимать нельзя — §13 ТЗ.
        self.fields["consent"].required = True
        self.fields["goal"].required = False
        self.fields["grade"].required = False

    def clean_consent(self):
        consent = self.cleaned_data.get("consent")
        if not consent:
            raise forms.ValidationError(
                _("Без согласия на обработку данных заявку принять не можем")
            )
        return consent


class EmailAuthenticationForm(AuthenticationForm):
    """Вход по email. Логина-псевдонима у нас нет — им и является email."""

    username = forms.EmailField(
        label=_("Email"),
        widget=forms.EmailInput(
            attrs={"class": INPUT_CLASSES, "autofocus": True, "autocomplete": "email"}
        ),
    )
    password = forms.CharField(
        label=_("Пароль"),
        strip=False,
        widget=forms.PasswordInput(
            attrs={"class": INPUT_CLASSES, "autocomplete": "current-password"}
        ),
    )

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": _("Не подходит email или пароль."),
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        # Архив вместо удаления (§13 ТЗ), но входить архивный уже не должен.
        if user.is_archived:
            raise forms.ValidationError(
                _("Этот аккаунт в архиве. Напишите репетитору, если это ошибка."),
                code="archived",
            )

    def clean(self):
        """Ограничение частоты (§13 ТЗ): пять неудач с адреса — и дверь закрыта.

        Считаем до проверки пароля: у запертого адреса пароль не сверяется
        вообще, поэтому перебирать через блокировку нечего.
        """
        ip = client_ip(self.request) if self.request else ""

        if services.is_login_blocked(ip):
            minutes = ceil(services.login_block_seconds_left(ip) / 60) or 1
            raise forms.ValidationError(
                ngettext(
                    "Слишком много неудачных попыток. Попробуйте через %(minutes)d "
                    "минуту. Если забыли пароль — напишите репетитору, он выдаст новый.",
                    "Слишком много неудачных попыток. Попробуйте через %(minutes)d "
                    "минут. Если забыли пароль — напишите репетитору, он выдаст новый.",
                    minutes,
                )
                % {"minutes": minutes},
                code="too_many_attempts",
            )

        try:
            return super().clean()
        except forms.ValidationError:
            services.register_failed_login(ip, self.data.get("username", ""))
            raise


class StyledPasswordChangeForm(PasswordChangeForm):
    """Стандартная смена пароля, только поля выглядят как остальные наши."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = INPUT_CLASSES


class ProfileForm(forms.ModelForm):
    """Что ученик правит у себя сам. Роль, архив и telegram_id сюда не входят."""

    timezone = forms.ChoiceField(label=_("Часовой пояс"))

    class Meta:
        model = User
        # Языка здесь нет намеренно: он меняется тем же переключателем, что
        # в шапке. Два разных способа выбрать язык неизбежно разъезжаются.
        fields = ["full_name", "timezone"]
        widgets = {
            "full_name": forms.TextInput(attrs={"class": INPUT_CLASSES}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Список поясов берём у системы, а не держим свой: он меняется.
        self.fields["timezone"].choices = [(tz, tz) for tz in sorted(available_timezones())]
        self.fields["timezone"].widget.attrs["class"] = INPUT_CLASSES

    def save(self, commit=True):
        user = super().save(commit=False)
        # Пояс выбрали руками — больше у браузера не спрашиваем.
        user.timezone_detected = True
        if commit:
            user.save()
        return user


class StudentCreationForm(forms.ModelForm):
    """Заведение ученика в админке. Пароль не спрашиваем — генерируем сами."""

    class Meta:
        model = User
        fields = ["email", "full_name", "role", "language", "timezone"]


class UserAdminForm(DjangoUserChangeForm):
    """Правка пользователя в админке: пароль показывается только хешем."""

    class Meta(DjangoUserChangeForm.Meta):
        model = User
        fields = "__all__"
