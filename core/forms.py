"""Формы публичной части."""

from django import forms
from django.utils.translation import gettext_lazy as _

from core.models import Lead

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
