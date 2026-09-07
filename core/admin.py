"""Админка репетитора. Пока только контент лендинга и заявки — §8 ТЗ."""

from adminsortable2.admin import SortableAdminMixin
from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from core.models import (
    CredentialItem,
    Direction,
    FaqItem,
    GalleryPhoto,
    Lead,
    SiteSettings,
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
