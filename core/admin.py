"""Админка репетитора: пользователи, контент лендинга, заявки — §8 ТЗ."""

from adminsortable2.admin import SortableAdminMixin
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.utils.translation import gettext_lazy as _

from core import services
from core.forms import StudentCreationForm, UserAdminForm
from core.models import (
    CredentialItem,
    Direction,
    FaqItem,
    GalleryPhoto,
    Lead,
    LoginAttempt,
    SiteSettings,
    StudentProfile,
    User,
)

admin.site.site_header = _("Панель репетитора")
admin.site.site_title = _("Панель репетитора")
admin.site.index_title = _("Управление сайтом")


@admin.register(SiteSettings)
class SiteSettingsAdmin(admin.ModelAdmin):
    """Настройки в единственном экземпляре: добавлять и удалять нечего."""

    fieldsets = (
        (_("Общее"), {"fields": ("owner_name", "is_accepting_students")}),
        (
            _("Обложка"),
            {
                "fields": (
                    "hero_title_ru",
                    "hero_title_es",
                    "hero_subtitle_ru",
                    "hero_subtitle_es",
                    "hero_cta_text_ru",
                    "hero_cta_text_es",
                    "hero_photo",
                )
            },
        ),
        (
            _("Обо мне"),
            {
                "fields": (
                    "about_title_ru",
                    "about_title_es",
                    "about_text_ru",
                    "about_text_es",
                    "about_photo",
                )
            },
        ),
        (_("Цена"), {"fields": ("price_hour_usd", "price_note_ru", "price_note_es")}),
        (
            _("Контакты"),
            {"fields": ("whatsapp_number", "telegram_username", "instagram_url")},
        ),
    )

    def has_add_permission(self, request):
        # Запись всегда одна, кнопка «Добавить» только путала бы.
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CredentialItem)
class CredentialItemAdmin(SortableAdminMixin, admin.ModelAdmin):
    list_display = ("text_ru", "period")
    search_fields = ("text_ru", "text_es")


@admin.register(Direction)
class DirectionAdmin(SortableAdminMixin, admin.ModelAdmin):
    list_display = ("title_ru", "title_es", "icon")
    search_fields = ("title_ru", "title_es")


@admin.register(FaqItem)
class FaqItemAdmin(SortableAdminMixin, admin.ModelAdmin):
    list_display = ("question_ru", "question_es")
    search_fields = ("question_ru", "question_es", "answer_ru", "answer_es")


@admin.register(GalleryPhoto)
class GalleryPhotoAdmin(SortableAdminMixin, admin.ModelAdmin):
    list_display = ("__str__", "image")


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "contact_type",
        "contact",
        "grade",
        "preferred_mode",
        "language",
        "created_at",
        "is_processed",
    )
    list_filter = ("is_processed", "contact_type", "preferred_mode", "language")
    search_fields = ("name", "contact", "goal")
    list_editable = ("is_processed",)
    date_hierarchy = "created_at"
    # Заявку присылает посетитель — руками её не заводим и не переписываем.
    readonly_fields = (
        "name",
        "contact",
        "contact_type",
        "grade",
        "goal",
        "preferred_mode",
        "language",
        "consent",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    @admin.action(description=_("Отметить как обработанные"))
    def mark_processed(self, request, queryset):
        updated = queryset.update(is_processed=True)
        self.message_user(request, _("Обработано заявок: %(count)d") % {"count": updated})

    actions = ["mark_processed"]


class StudentProfileInline(admin.StackedInline):
    """Профиль ученика правится там же, где сам ученик."""

    model = StudentProfile
    can_delete = False
    verbose_name_plural = _("Профиль ученика")
    extra = 0


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    """Ученики и репетитор. Пароль не вводим — он выдаётся сгенерированным."""

    form = UserAdminForm
    add_form = StudentCreationForm
    inlines = [StudentProfileInline]

    list_display = ("full_name", "email", "role", "language", "is_archived", "created_at")
    list_filter = ("role", "language", "is_archived", "must_change_password")
    search_fields = ("full_name", "email", "telegram_username")
    ordering = ("full_name",)
    filter_horizontal = ("groups", "user_permissions")
    readonly_fields = ("created_at", "last_login")

    fieldsets = (
        (None, {"fields": ("email", "password", "full_name", "role")}),
        (_("Настройки"), {"fields": ("language", "timezone", "timezone_detected")}),
        (_("Telegram"), {"fields": ("telegram_id", "telegram_username")}),
        (
            _("Доступ"),
            {
                "fields": (
                    "must_change_password",
                    "is_archived",
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        (_("Служебное"), {"fields": ("last_login", "created_at")}),
    )

    add_fieldsets = (
        (
            None,
            {
                "description": _(
                    "Пароль сгенерируется сам и покажется один раз после сохранения."
                ),
                "fields": ("email", "full_name", "role", "language", "timezone"),
            },
        ),
    )

    def get_inline_instances(self, request, obj=None):
        # На форме создания профиля ещё нет — сначала заводим сам аккаунт,
        # а класс, цель и ссылку на созвон заполняем на следующем шаге.
        if obj is None:
            return []
        return super().get_inline_instances(request, obj)

    def save_model(self, request, obj, form, change):
        if change:
            super().save_model(request, obj, form, change)
            return

        # Новому пользователю выдаём пароль и требуем сменить его при входе.
        # Открытым текстом он существует ровно здесь и ровно один раз:
        # в базе только хеш, посмотреть пароль ещё раз нельзя.
        raw_password = services.issue_password(obj)
        self.message_user(
            request,
            _(
                "Пароль для %(email)s: %(password)s — запишите его сейчас и передайте "
                "ученику. Второй раз он не покажется. При первом входе ученик "
                "обязан сменить его."
            )
            % {"email": obj.email, "password": raw_password},
            level=messages.WARNING,
        )

    @admin.action(description=_("Отправить в архив"))
    def archive(self, request, queryset):
        # Данные несовершеннолетних не удаляем, а архивируем (§13 ТЗ).
        updated = queryset.update(is_archived=True)
        self.message_user(request, _("В архиве: %(count)d") % {"count": updated})

    actions = ["archive"]


@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    """Только посмотреть: кто и куда ломился. Заводить руками нечего."""

    list_display = ("created_at", "ip", "email")
    list_filter = ("created_at",)
    search_fields = ("ip", "email")
    date_hierarchy = "created_at"
    readonly_fields = ("ip", "email", "created_at")

    def has_add_permission(self, request):
        return False
