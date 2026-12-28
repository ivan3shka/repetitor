"""Формы сайта: заявка с лендинга, вход, профиль, заведение ученика."""

from datetime import datetime
from math import ceil
from zoneinfo import available_timezones

from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    SetPasswordForm,
)
from django.contrib.auth.forms import UserChangeForm as DjangoUserChangeForm
from django.core.validators import MaxLengthValidator
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from core import files as files_module
from core import devices, services
from core.ip import client_ip
from core.templatetags.landing import loc
from core.choices import AuthorRole, ContactType, Duration, ExceptionType, Mode, Weekday
from core.models import (
    Availability,
    AvailabilityException,
    Direction,
    Homework,
    Lead,
    Lesson,
    SiteSettings,
    User,
)
from core.models.payments import MAX_SUBSCRIPTION_LESSONS

# Одинаковое оформление полей: белый фон, обводка, при фокусе рамка потолще.
# Утолщение рисуем внутренней тенью, а не увеличением border с 1px до 2px:
# тень не влияет на размеры элемента, поэтому фокус не двигает вёрстку. С
# border-2 селект при клике подрастал на 2px и перекладывал страницу под собой,
# из-за чего Chrome закрывал уже открывшийся нативный список.
INPUT_CLASSES = (
    "w-full rounded-ctl border border-grid bg-surface px-3 py-2 text-base "
    "text-ink placeholder:text-ink-soft focus:border-ink focus:outline-none "
    "focus:shadow-[inset_0_0_0_2px_theme(colors.ink)]"
)

# Пояса, которые у нас выбирают на самом деле: репетитор в Буэнос-Айресе,
# ученики — в России, США, Аргентине и Испании. Показываем их кнопками над полем,
# чтобы обычному человеку не пришлось искать вообще ничего. Уфа — это
# Asia/Yekaterinburg: свой пояс у неё есть, а своей зоны в базе tzdata нет.
QUICK_TIMEZONES = [
    ("America/Argentina/Buenos_Aires", _("Буэнос-Айрес")),
    ("Europe/Moscow", _("Москва")),
    ("Asia/Yekaterinburg", _("Уфа")),
    ("America/New_York", _("Нью-Йорк")),
    ("America/Chicago", _("Чикаго")),
    ("America/Los_Angeles", _("Лос-Анджелес")),
    ("Europe/Madrid", _("Мадрид")),
]

# id списка подсказок. Шаблон рисует <datalist> с этим id, поле ссылается на него.
TIMEZONE_DATALIST_ID = "timezone-options"


class DirectionField(forms.ModelChoiceField):
    """Список направлений на языке страницы, а не всегда по-русски."""

    def label_from_instance(self, direction):
        return loc(direction, "title")


class LeadForm(forms.ModelForm):
    """Заявка с лендинга. Язык подставляет вьюха, его в форме нет."""

    direction = DirectionField(
        queryset=Direction.objects.none(),
        required=False,
        label=_("С чем помочь"),
        empty_label=_("Другое"),
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )

    class Meta:
        model = Lead
        fields = [
            "direction",
            "name",
            "contact_type",
            "contact",
            "goal",
            "consent",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": INPUT_CLASSES}),
            "contact_type": forms.Select(attrs={"class": INPUT_CLASSES}),
            "contact": forms.TextInput(attrs={"class": INPUT_CLASSES}),
            "goal": forms.Textarea(attrs={"class": INPUT_CLASSES, "rows": 3}),
            "consent": forms.CheckboxInput(
                attrs={"class": "mt-0.5 h-5 w-5 shrink-0 accent-blue"}
            ),
        }
        labels = {
            "name": _("Как вас зовут"),
            "contact_type": _("Где удобнее связаться"),
            "contact": _("Контакт"),
            "goal": _("Что хочется подтянуть (необязательно)"),
            "consent": _("Согласен на обработку персональных данных"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["direction"].queryset = Direction.objects.exclude(slug=None)
        # ВКонтакте предлагаем, только когда у репетитора самого есть там страница:
        # иначе человек оставит контакт, по которому ему не ответят.
        if not SiteSettings.load().vk_url:
            self.fields["contact_type"].choices = [
                choice
                for choice in ContactType.choices
                if choice[0] != ContactType.VK
            ]
        # Без галочки согласия заявку принимать нельзя — §13 ТЗ.
        self.fields["consent"].required = True
        # Подсказка из модели написана для админки, посетителю она не нужна.
        self.fields["consent"].help_text = _(
            "Если ученику нет 18 лет, заявку отправляет родитель."
        )
        goal = self.fields["goal"]
        goal.required = False
        goal.validators.append(MaxLengthValidator(services.MAX_COMMENT_LENGTH))
        goal.widget.attrs["maxlength"] = services.MAX_COMMENT_LENGTH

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
        # Логин считаем отдельным счётчиком: перебор с меняющихся адресов
        # в счётчик по IP не упирается вообще.
        email = self.data.get("username", "")

        # Знакомое устройство чужие неудачи не запирают (core/devices.py).
        device = devices.login_key(self.request, email) if self.request else ""

        if services.is_login_blocked(ip, email, device):
            minutes = (
                ceil(services.login_block_seconds_left(ip, email, device) / 60) or 1
            )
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
            services.register_failed_login(ip, email, device)
            raise


class AdminEmailAuthenticationForm(EmailAuthenticationForm):
    """Тот же вход для /admin/, чтобы счётчик неудач был один на обе двери.

    У админки своя форма, без ограничения частоты, и пароль репетитора можно
    было перебирать через неё сколько угодно (§13 ТЗ).
    """

    error_messages = {
        **EmailAuthenticationForm.error_messages,
        "invalid_login": AdminAuthenticationForm.error_messages["invalid_login"],
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        # Стандартная форма админки проверяет это же: ученику сюда нельзя.
        if not user.is_staff:
            raise self.get_invalid_login_error()


class StyledPasswordChangeForm(PasswordChangeForm):
    """Стандартная смена пароля, только поля выглядят как остальные наши."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = INPUT_CLASSES


class StyledSetPasswordForm(SetPasswordForm):
    """Новый пароль по ссылке из бота: старый не спрашиваем, его забыли."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = INPUT_CLASSES


class ProfileForm(forms.ModelForm):
    """Что ученик правит у себя сам. Роль, архив и telegram_id сюда не входят."""

    # Поле ввода с подсказками, а не список: поясов около шестисот, и выпадающим
    # списком их не прочесть. В datalist браузер сам ищет по подстроке — «Buenos»
    # оставляет одну строку из шестисот. Проверка осталась прежней, по списку
    # системы: что бы человек ни напечатал, непонятный пояс форма не примет.
    timezone = forms.ChoiceField(
        label=_("Часовой пояс"),
        error_messages={
            "invalid_choice": _(
                "Такого пояса нет. Начните печатать название города — "
                "браузер подскажет остальное."
            )
        },
    )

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
        self.fields["timezone"].widget = forms.TextInput(
            attrs={
                "class": INPUT_CLASSES,
                "list": TIMEZONE_DATALIST_ID,
                # autocomplete=off, иначе поверх подсказок браузера ложится его
                # же история ввода и список поясов закрывается ею.
                "autocomplete": "off",
                "placeholder": "Europe/Madrid",
            }
        )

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


class MultipleFileInput(forms.ClearableFileInput):
    """Поле выбора нескольких файлов сразу.

    Django намеренно не разрешает `multiple` у обычного FileInput: одиночное
    поле умеет достать из запроса только последний файл. Разрешаем явно и
    ниже разбираем список руками — так это и описано в документации.
    """

    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """FileField, который возвращает список файлов, а не один."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        clean_one = super().clean
        if isinstance(data, (list, tuple)):
            return [clean_one(item, initial) for item in data if item]
        return [clean_one(data, initial)] if data else []


class AttachmentsMixin:
    """Общая часть форм с файлами: проверка размера, количества и типа.

    Правила живут в core/files.py — форма их только вызывает, чтобы кабинет,
    админка и бот отказывали одинаково.
    """

    def clean_files(self):
        files = self.cleaned_data.get("files") or []
        # ValidationError отсюда Django сам покажет рядом с полем.
        return files_module.validate_uploads(files)


class MessageForm(AttachmentsMixin, forms.Form):
    """Сообщение в ленту от ученика: текст, файлы и необязательная привязка к ДЗ."""

    text = forms.CharField(
        label=_("Сообщение"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 3,
                "placeholder": _("Вопрос или комментарий к работе"),
            }
        ),
        max_length=services.MAX_MESSAGE_LENGTH,
    )
    homework = forms.ModelChoiceField(
        label=_("Это по домашке"),
        queryset=Homework.objects.none(),
        required=False,
        empty_label=_("Просто вопрос"),
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    files = MultipleFileField(label=_("Файлы"), required=False)

    def __init__(self, *args, student=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.student = student
        # Выбрать можно только свою домашку: подставленный чужой id сюда
        # не пройдёт — его просто нет в queryset (§13 ТЗ).
        self.fields["homework"].queryset = services.homework_choices(student)
        self.fields["files"].widget.attrs["class"] = "w-full text-small text-ink-soft"
        self.fields["files"].widget.attrs["accept"] = ",".join(
            sorted(files_module.ALLOWED_TYPES)
        )

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("text") or "").strip() and not cleaned.get("files"):
            raise forms.ValidationError(
                _("Напишите что-нибудь или приложите файл.")
            )
        return cleaned


class RescheduleForm(forms.Form):
    """Запрос на перенос: выбранный слот и необязательный комментарий (§5 ТЗ).

    Слоты приходят из services готовым списком и становятся вариантами выбора.
    Ничего, кроме них, форма не примет: подставленное руками время не окажется
    среди choices и до services не дойдёт.
    """

    slot = forms.ChoiceField(label=_("Новое время"))
    comment = forms.CharField(
        label=_("Комментарий"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 3,
                "placeholder": _("Почему переносим — если хочется объяснить"),
            }
        ),
        max_length=services.MAX_COMMENT_LENGTH,
    )

    def __init__(self, *args, slots=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.slots = list(slots)
        self.fields["slot"].choices = [
            (slot.value, slot.value) for slot in self.slots
        ]
        self.fields["slot"].error_messages["invalid_choice"] = _(
            "Это время уже занято. Выберите другое."
        )

    def clean_slot(self):
        # В базу уходит момент по UTC: в значении варианта он и лежит.
        return datetime.fromisoformat(self.cleaned_data["slot"])


class CancelForm(forms.Form):
    """Отмена урока учеником. Причина необязательна, но репетитору полезна."""

    comment = forms.CharField(
        label=_("Причина"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 2,
                "placeholder": _("Что случилось — по желанию"),
            }
        ),
        max_length=services.MAX_COMMENT_LENGTH,
    )


class ReviewForm(forms.Form):
    """Отзыв из кабинета: звёзды, текст, кто пишет и скрывать ли имя (§7 ТЗ).

    Не ModelForm: отзыв заводит services.create_review — он же ставит язык
    и уведомляет репетитора. Форма только собирает и проверяет введённое.
    """

    RATINGS = [(number, "★" * number) for number in range(1, 6)]

    rating = forms.TypedChoiceField(
        label=_("Оценка"),
        choices=RATINGS,
        coerce=int,
        widget=forms.RadioSelect(attrs={"class": "peer sr-only"}),
        help_text=_("На сайте не показывается — её видит только репетитор."),
    )
    text = forms.CharField(
        label=_("Отзыв"),
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 5,
                "placeholder": _("Что изменилось, что понравилось, что нет"),
            }
        ),
        max_length=services.MAX_COMMENT_LENGTH,
    )
    author_role = forms.ChoiceField(
        label=_("Кто пишет"),
        choices=AuthorRole.choices,
        initial=AuthorRole.STUDENT,
        widget=forms.RadioSelect(attrs={"class": "peer sr-only"}),
    )
    is_anonymous = forms.BooleanField(
        label=_("Отправить анонимно"),
        required=False,
        help_text=_("Имя не попадёт на сайт."),
    )

    def clean_text(self):
        text = self.cleaned_data["text"].strip()
        if not text:
            raise forms.ValidationError(_("Напишите пару слов."))
        return text


class ResolveRescheduleForm(forms.Form):
    """Решение репетитора по запросу на перенос. Живёт на странице запроса в админке.

    Само решение — это кнопка, а не поле: «подтвердить» и «отклонить» приходят
    разными именами в POST. Здесь только комментарий, который увидит ученик.
    """

    comment = forms.CharField(
        label=_("Комментарий ученику"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "cols": 60}),
        help_text=_("Уйдёт вместе с решением. Особенно нужен при отказе."),
    )


class CancelDaysForm(forms.Form):
    """Массовая отмена: день или неделя целиком, с причиной (§5 и §8 ТЗ)."""

    reason = forms.CharField(
        label=_("Причина"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "cols": 60}),
        help_text=_("Попадёт в уведомление каждому затронутому ученику."),
    )


class TutorReplyForm(AttachmentsMixin, forms.Form):
    """Ответ репетитора в ленту ученика. Живёт на странице ленты в админке."""

    text = forms.CharField(label=_("Ответ"), required=False, widget=forms.Textarea(attrs={"rows": 4, "cols": 60}))
    homework = forms.ModelChoiceField(
        label=_("По домашке"),
        queryset=Homework.objects.none(),
        required=False,
        empty_label=_("Без привязки"),
    )
    files = MultipleFileField(label=_("Файлы"), required=False)

    def __init__(self, *args, student=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.student = student
        self.fields["homework"].queryset = services.homework_choices(student)

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("text") or "").strip() and not cleaned.get("files"):
            raise forms.ValidationError(_("Пустой ответ отправлять некуда."))
        return cleaned


class TutorChatForm(TutorReplyForm):
    """Тот же ответ, но на странице чата в кабинете (§16 ТЗ).

    Поля и проверки наследуются целиком: разойтись правилам «что считать
    пустым ответом» между кабинетом и админкой нельзя. Отличается только
    одежда — в админке Tailwind нет, а в кабинете поля обязаны выглядеть
    как все остальные.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["text"].widget = forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 3,
                "placeholder": _("Ответ ученику"),
            }
        )
        self.fields["homework"].widget.attrs["class"] = INPUT_CLASSES
        self.fields["files"].widget.attrs["class"] = "w-full text-small text-ink-soft"
        self.fields["files"].widget.attrs["accept"] = ",".join(
            sorted(files_module.ALLOWED_TYPES)
        )


class LessonChoiceField(forms.ModelChoiceField):
    """Выбор урока по времени репетитора, а не по строке из ``Lesson.__str__``.

    В базе время в UTC, и по умолчанию в списке стояло бы именно оно. Пояс
    репетитора на запрос уже включён (UserTimezoneMiddleware), поэтому
    достаточно перевести момент в местный и отформатировать (§15 ТЗ).
    """

    def label_from_instance(self, lesson):
        return date_format(timezone.localtime(lesson.starts_at_utc), "j E Y, H:i")


# Поле даты и времени: нативный выбор браузера. Формат у datetime-local один
# и тот же во всех браузерах, локали он не подчиняется, поэтому и разбираем
# его явно. Секунд в нём нет.
#
# Значение берём из services, а не пишем второй раз: тем же форматом там
# собираются ссылки из календаря, которые это поле и заполняют. Разъехавшись,
# два таких формата сломали бы подстановку молча.
DATETIME_LOCAL = services.CALENDAR_AT


class TutorHomeworkForm(AttachmentsMixin, forms.Form):
    """Задание к уроку: текст, срок и файлы. §8 и §16 ТЗ.

    Срок вводится в поясе репетитора: введённое время приходит сюда наивным,
    и `DateTimeField` сам переводит его в UTC по текущему поясу. В базу, как
    и везде, уходит UTC (§15 ТЗ).
    """

    lesson = LessonChoiceField(
        label=_("К какому уроку"),
        queryset=Lesson.objects.none(),
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    text = forms.CharField(
        label=_("Задание"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 4,
                "placeholder": _("Что сделать. Можно оставить пустым, если всё в файлах"),
            }
        ),
    )
    due_at = forms.DateTimeField(
        label=_("Срок сдачи"),
        input_formats=[DATETIME_LOCAL, "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={"class": INPUT_CLASSES, "type": "datetime-local"},
            format=DATETIME_LOCAL,
        ),
    )
    files = MultipleFileField(
        label=_("Файлы с условием"),
        required=False,
    )

    def __init__(self, *args, student=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.student = student
        # Задать домашку можно только к уроку этого ученика: подставленный
        # чужой номер сюда не пройдёт — его нет в queryset (§13 ТЗ).
        self.fields["lesson"].queryset = services.homework_lesson_choices(student)
        self.fields["files"].widget.attrs["class"] = "w-full text-small text-ink-soft"
        self.fields["files"].widget.attrs["accept"] = ",".join(
            sorted(files_module.ALLOWED_TYPES)
        )

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("text") or "").strip() and not cleaned.get("files"):
            raise forms.ValidationError(
                _("Напишите задание или приложите файл с условием.")
            )
        return cleaned


class HomeworkCheckForm(AttachmentsMixin, forms.Form):
    """Проверка работы: комментарий и файлы с разбором. §16 ТЗ.

    Отдельного поля «статус» здесь нет нарочно. «Проверено» — это не галочка,
    а факт: ответ репетитора по этой домашке, пришедший после сдачи. Считает
    его services.homework_card, и считает одинаково для кабинета ученика,
    списка репетитора и бота (§2 ТЗ).
    """

    text = forms.CharField(
        label=_("Комментарий"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 3,
                "placeholder": _("Что получилось, что поправить"),
            }
        ),
    )
    files = MultipleFileField(label=_("Файлы"), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["files"].widget.attrs["class"] = "w-full text-small text-ink-soft"
        self.fields["files"].widget.attrs["accept"] = ",".join(
            sorted(files_module.ALLOWED_TYPES)
        )

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("text") or "").strip() and not cleaned.get("files"):
            raise forms.ValidationError(
                _("Пустую проверку ученику отправлять незачем.")
            )
        return cleaned


class TutorNotesForm(forms.Form):
    """Заметки репетитора об ученике. Правятся прямо в его карточке (§16 ТЗ).

    Обычная форма, а не ModelForm по StudentProfile: сохранение живёт в
    services, туда же смотрят и админка, и кабинет. Форма только принимает
    текст.
    """

    my_notes = forms.CharField(
        label=_("Мои заметки"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 8,
                "placeholder": _(
                    "Например: где занимаемся, что даётся легко, а что трудно, "
                    "как лучше объяснять, чем увлекается"
                ),
            }
        ),
    )


# --- Уроки в календаре репетитора. §16 ТЗ -------------------------------------


class TutorLessonForm(forms.Form):
    """Новый урок с календаря: кому, когда, сколько и в каком формате.

    Время вводится в поясе репетитора: наивное значение из браузера
    `DateTimeField` сам переводит в UTC по включённому на запрос поясу. В базу,
    как и везде, уходит UTC (§15 ТЗ).
    """

    student = forms.ModelChoiceField(
        label=_("Ученик"),
        queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    starts_at = forms.DateTimeField(
        label=_("Начало"),
        input_formats=[DATETIME_LOCAL, "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={"class": INPUT_CLASSES, "type": "datetime-local"},
            format=DATETIME_LOCAL,
        ),
    )
    duration_minutes = forms.TypedChoiceField(
        label=_("Длительность"),
        choices=Duration.offered(),
        coerce=int,
        initial=Duration.SHORT,
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    mode = forms.ChoiceField(
        label=_("Формат"),
        choices=Mode.choices,
        initial=Mode.ONLINE,
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    location = forms.CharField(
        label=_("Ссылка или адрес"),
        required=False,
        help_text=_("Только если в этот раз не как обычно"),
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLASSES,
                "placeholder": _("Пусто — возьмём из профиля ученика"),
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Архивным уроков не ставим: у них кабинет и бот закрыты.
        self.fields["student"].queryset = services.active_students()


class TutorLessonMoveForm(forms.Form):
    """Перенос урока решением репетитора: только новое время (§16 ТЗ).

    Длительность и формат остаются как были — переносится этот урок, а не
    заводится новый.
    """

    starts_at = forms.DateTimeField(
        label=_("Новое начало"),
        input_formats=[DATETIME_LOCAL, "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={"class": INPUT_CLASSES, "type": "datetime-local"},
            format=DATETIME_LOCAL,
        ),
    )


class TutorCancelForm(CancelForm):
    """Отмена урока репетитором. Причина уходит ученику уведомлением (§10 ТЗ)."""

    comment = forms.CharField(
        label=_("Причина"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 2,
                "placeholder": _("Что случилось — ученик это увидит"),
            }
        ),
    )


class TutorLessonNotesForm(forms.Form):
    """Заметки после урока. Ученик их не видит (§3 ТЗ)."""

    tutor_notes = forms.CharField(
        label=_("Заметки после урока"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": INPUT_CLASSES,
                "rows": 3,
                "placeholder": _("Что прошли, на что обратить внимание в следующий раз"),
            }
        ),
    )


class AvailabilityAdminForm(forms.ModelForm):
    """Окно недели. Проверяем то, что модель проверить не может.

    Окно с концом раньше начала не ломается — оно просто ничего не даёт:
    слотов из него нарезается ноль. Молча принять такую строку хуже, чем
    отказать: расписание выглядит заполненным, а свободного времени нет.
    """

    class Meta:
        model = Availability
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        time_from = cleaned.get("time_from")
        time_to = cleaned.get("time_to")
        if time_from and time_to and time_from >= time_to:
            raise forms.ValidationError(
                _(
                    "«С» должно быть раньше «По». Окно через полночь заводится "
                    "двумя строками — до 23:59 и с 00:00."
                )
            )
        return cleaned


class AvailabilityExceptionAdminForm(forms.ModelForm):
    """Исключение на дату: закрыть день или открыть дополнительное окно.

    У дополнительного окна время обязательно: без него `get_free_slots`
    такую строку пропускает, и «дополнительное окно» не появляется нигде.
    """

    class Meta:
        model = AvailabilityException
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("type") != ExceptionType.EXTRA:
            return cleaned

        time_from = cleaned.get("time_from")
        time_to = cleaned.get("time_to")
        if not time_from or not time_to:
            raise forms.ValidationError(
                _("У дополнительного окна укажите «С» и «По» — иначе его не будет.")
            )
        if time_from >= time_to:
            raise forms.ValidationError(_("«С» должно быть раньше «По»."))
        return cleaned


# --- Расписание в кабинете репетитора. §16 ТЗ ---------------------------------

# Нативные поля браузера отдают время и дату всегда в одном виде, локали они
# не подчиняются, — поэтому и разбираем их явно, как DATETIME_LOCAL выше.
TIME_LOCAL = "%H:%M"
DATE_LOCAL = "%Y-%m-%d"


class TutorWindowForm(AvailabilityAdminForm):
    """Окно недели из кабинета. Проверки те же, что в админке (§2 ТЗ).

    Наследуемся от формы админки нарочно: правило «конец позже начала» одно,
    и жить оно должно в одном месте. Здесь добавляется только оформление —
    и разбор того, что присылают нативные поля браузера.
    """

    class Meta(AvailabilityAdminForm.Meta):
        widgets = {
            "weekday": forms.Select(attrs={"class": INPUT_CLASSES}),
            "time_from": forms.TimeInput(
                attrs={"class": INPUT_CLASSES, "type": "time"}, format=TIME_LOCAL
            ),
            "time_to": forms.TimeInput(
                attrs={"class": INPUT_CLASSES, "type": "time"}, format=TIME_LOCAL
            ),
            "mode": forms.Select(attrs={"class": INPUT_CLASSES}),
            "location": forms.TextInput(
                attrs={
                    "class": INPUT_CLASSES,
                    "placeholder": _("Где занимаемся в это окно"),
                }
            ),
            "buffer_before_minutes": forms.NumberInput(
                attrs={"class": INPUT_CLASSES, "min": 0, "step": 5}
            ),
            "buffer_after_minutes": forms.NumberInput(
                attrs={"class": INPUT_CLASSES, "min": 0, "step": 5}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("time_from", "time_to"):
            self.fields[name].input_formats = [TIME_LOCAL, "%H:%M:%S"]


class TutorExceptionForm(AvailabilityExceptionAdminForm):
    """Исключение на дату из кабинета. Проверки те же, что в админке."""

    class Meta(AvailabilityExceptionAdminForm.Meta):
        widgets = {
            "date": forms.DateInput(
                attrs={"class": INPUT_CLASSES, "type": "date"}, format=DATE_LOCAL
            ),
            "type": forms.Select(attrs={"class": INPUT_CLASSES}),
            "time_from": forms.TimeInput(
                attrs={"class": INPUT_CLASSES, "type": "time"}, format=TIME_LOCAL
            ),
            "time_to": forms.TimeInput(
                attrs={"class": INPUT_CLASSES, "type": "time"}, format=TIME_LOCAL
            ),
            "mode": forms.Select(attrs={"class": INPUT_CLASSES}),
            "location": forms.TextInput(
                attrs={
                    "class": INPUT_CLASSES,
                    "placeholder": _("Где занимаемся в это окно"),
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date"].input_formats = [DATE_LOCAL, "%d.%m.%Y"]
        for name in ("time_from", "time_to"):
            self.fields[name].input_formats = [TIME_LOCAL, "%H:%M:%S"]


class TutorSeriesForm(forms.Form):
    """Серия занятий из кабинета репетитора: заведение и правка. §16 ТЗ.

    День недели и время — в поясе репетитора, а не ученика: заводит серию он,
    и держать в голове чужое время при этом не должен. Перевод в время
    ученика, каким серия лежит в базе, делает services.series_when — здесь
    только поля (§2 и §15 ТЗ).

    Правка отличается от заведения двумя вещами: ученика менять уже нельзя —
    серия принадлежит человеку, — а дата означает не «действует с», а «с
    какой даты применить»: до неё расписание остаётся прежним.
    """

    student = forms.ModelChoiceField(
        label=_("Ученик"),
        queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    weekday = forms.TypedChoiceField(
        label=_("День недели"),
        choices=Weekday.choices,
        coerce=int,
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    time_local = forms.TimeField(
        label=_("Время"),
        input_formats=[TIME_LOCAL, "%H:%M:%S"],
        widget=forms.TimeInput(
            attrs={"class": INPUT_CLASSES, "type": "time"}, format=TIME_LOCAL
        ),
    )
    duration_minutes = forms.TypedChoiceField(
        label=_("Длительность"),
        choices=Duration.offered(),
        coerce=int,
        initial=Duration.SHORT,
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    mode = forms.ChoiceField(
        label=_("Формат"),
        choices=Mode.choices,
        initial=Mode.ONLINE,
        widget=forms.Select(attrs={"class": INPUT_CLASSES}),
    )
    start = forms.DateField(
        label=_("Действует с"),
        input_formats=[DATE_LOCAL, "%d.%m.%Y"],
        widget=forms.DateInput(
            attrs={"class": INPUT_CLASSES, "type": "date"}, format=DATE_LOCAL
        ),
    )

    allow_overlap = forms.BooleanField(
        label=_("Поставить поверх других уроков"),
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "mt-2 h-5 w-5 accent-blue"}),
        help_text=_("Лишние потом перенесите: они будут видны на «Сегодня»."),
    )

    def __init__(self, *args, series=None, ask_overlap=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.series = series
        # Галочка появляется, только когда время и правда занято.
        if not ask_overlap:
            del self.fields["allow_overlap"]
        if series is None:
            # Архивным серии не заводим: у них кабинет и бот закрыты.
            self.fields["student"].queryset = services.active_students()
            self.fields["start"].help_text = _(
                "С этой даты и вперёд построятся уроки. Задним числом их никто "
                "не создаёт."
            )
            return

        del self.fields["student"]
        self.fields["duration_minutes"].choices = Duration.offered(
            series.duration_minutes
        )
        self.fields["start"].label = _("Применить с")
        self.fields["start"].help_text = _(
            "До этой даты расписание останется прежним: прошедшие и уже "
            "перенесённые уроки правка не трогает."
        )


class TutorSubscriptionForm(forms.Form):
    """Оплата абонемента: сколько занятий, с какой даты, когда следующая. §17 ТЗ."""

    lessons = forms.IntegerField(
        label=_("Сколько занятий оплачено"),
        min_value=1,
        max_value=MAX_SUBSCRIPTION_LESSONS,
        widget=forms.NumberInput(attrs={"class": INPUT_CLASSES, "inputmode": "numeric"}),
        help_text=_("Один урок считается за одно занятие, сколько бы он ни длился."),
    )
    starts_on = forms.DateField(
        label=_("Считать уроки с"),
        input_formats=[DATE_LOCAL, "%d.%m.%Y"],
        widget=forms.DateInput(
            attrs={"class": INPUT_CLASSES, "type": "date"}, format=DATE_LOCAL
        ),
        help_text=_("Уроки до этой даты в абонемент не попадут."),
    )
    next_payment_on = forms.DateField(
        label=_("Следующая оплата"),
        required=False,
        input_formats=[DATE_LOCAL, "%d.%m.%Y"],
        widget=forms.DateInput(
            attrs={"class": INPUT_CLASSES, "type": "date"}, format=DATE_LOCAL
        ),
        help_text=_("Ученик увидит эту дату. Можно оставить пустой."),
    )


class DurationAdminForm(forms.ModelForm):
    """Серия или урок в админке: длительности те же, что в кабинете."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "duration_minutes" in self.fields:
            self.fields["duration_minutes"].choices = Duration.offered(
                self.instance.duration_minutes
            )


class HomeworkAdminForm(forms.ModelForm):
    """Домашка в админке: текст, срок и файлы с заданием одной формой."""

    files = MultipleFileField(
        label=_("Добавить файлы"),
        required=False,
        help_text=_("jpg, png, heic или pdf, до 10 МБ каждый, не больше 10 за раз"),
    )

    class Meta:
        model = Homework
        fields = ["lesson", "text", "due_at_utc"]

    def clean_files(self):
        return files_module.validate_uploads(self.cleaned_data.get("files") or [])
