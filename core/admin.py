"""Админка репетитора: пользователи, контент лендинга, заявки — §8 ТЗ."""

from adminsortable2.admin import SortableAdminMixin
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.contenttypes.admin import GenericTabularInline
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from core import services
from core.forms import (
    HomeworkAdminForm,
    StudentCreationForm,
    TutorReplyForm,
    UserAdminForm,
)
from core.choices import LessonStatus, Role
from core.models import (
    Attachment,
    CredentialItem,
    Direction,
    FaqItem,
    GalleryPhoto,
    Homework,
    Lead,
    Lesson,
    LoginAttempt,
    Notification,
    SiteSettings,
    StudentProfile,
    Thread,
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


class AttachmentInline(GenericTabularInline):
    """Уже загруженные файлы. Добавляются они полем «Файлы» в самой форме:
    так они проходят через проверку размера, типа и конвертацию HEIC.
    Здесь их можно только посмотреть и удалить лишний."""

    model = Attachment
    extra = 0
    can_delete = True
    fields = ("original_name", "file", "size", "uploaded_by", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Homework)
class HomeworkAdmin(admin.ModelAdmin):
    """Домашка к уроку: текст, срок и файлы с заданием одной формой (§8 ТЗ)."""

    form = HomeworkAdminForm
    inlines = [AttachmentInline]

    list_display = ("student_name", "lesson_at", "due_at_utc", "state")
    list_filter = ("lesson__student", "due_at_utc")
    search_fields = ("text", "lesson__student__full_name")
    date_hierarchy = "due_at_utc"
    autocomplete_fields = ["lesson"]

    @admin.display(description=_("Ученик"), ordering="lesson__student__full_name")
    def student_name(self, obj):
        return obj.lesson.student.full_name

    @admin.display(description=_("Урок"), ordering="lesson__starts_at_utc")
    def lesson_at(self, obj):
        return obj.lesson.starts_at_utc

    @admin.display(description=_("Состояние"))
    def state(self, obj):
        card = services.homework_card(obj)
        if card.is_checked:
            return _("Проверено")
        return _("Сдано") if card.is_submitted else _("Не сдано")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # Файлы кладём через сервис — он один на сайт, админку и бота.
        files = form.cleaned_data.get("files")
        if files:
            services.save_attachments(obj, files, uploaded_by=request.user)


@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    """Список уроков. Нужен домашке: без него нечего искать в поле «Урок»."""

    list_display = ("starts_at_utc", "student", "duration_minutes", "mode", "status")
    list_filter = ("status", "mode", "student")
    search_fields = ("student__full_name", "student__email")
    date_hierarchy = "starts_at_utc"
    autocomplete_fields = ["student"]

    @admin.action(description=_("Отметить проведёнными"))
    def mark_done(self, request, queryset):
        # Через сервис, а не queryset.update(): вместе со статусом растёт
        # счётчик занятий, а на пятом ученику предлагается оставить отзыв.
        done = 0
        for lesson in queryset.exclude(status=LessonStatus.DONE):
            services.mark_lesson_done(lesson)
            done += 1
        self.message_user(request, _("Проведено: %(count)d") % {"count": done})

    @admin.action(description=_("Отменить и предупредить учеников"))
    def cancel(self, request, queryset):
        # Отмена репетитора применяется сразу, а ученику уходит уведомление
        # из очереди — молча отменять урок нельзя (§5 и §10 ТЗ).
        cancelled = 0
        for lesson in queryset.exclude(status=LessonStatus.CANCELLED):
            services.cancel_lesson(lesson, by=Role.TUTOR)
            cancelled += 1
        self.message_user(request, _("Отменено: %(count)d") % {"count": cancelled})

    actions = ["mark_done", "cancel"]


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """Очередь уведомлений: только посмотреть, что ушло и что застряло.

    Руками сюда ничего не добавляют и ничего не правят: записи создают
    события, а разбирает очередь команда send_notifications (§10 ТЗ).
    """

    list_display = ("created_at", "user", "kind", "status", "attempts", "sent_at")
    list_filter = ("status", "kind")
    search_fields = ("user__full_name", "user__email", "text", "key")
    date_hierarchy = "created_at"
    readonly_fields = (
        "user",
        "kind",
        "key",
        "text",
        "link",
        "status",
        "attempts",
        "last_error",
        "send_after",
        "created_at",
        "sent_at",
        "seen_at",
    )

    def has_add_permission(self, request):
        return False


@admin.register(Thread)
class ThreadAdmin(admin.ModelAdmin):
    """Лента сообщений: список учеников с непрочитанным и ответ с файлом."""

    list_display = ("student", "last_message_at", "unread_for_tutor", "open_link")
    list_filter = ("unread_for_tutor",)
    search_fields = ("student__full_name", "student__email")
    readonly_fields = ("student", "last_message_at", "unread_for_tutor", "unread_for_student")

    def has_add_permission(self, request):
        # Лента заводится сама при первом сообщении, руками её создавать незачем.
        return False

    @admin.display(description=_("Лента"))
    def open_link(self, obj):
        url = reverse("admin:core_thread_reply", args=[obj.pk])
        return format_html('<a href="{}">{}</a>', url, _("Открыть и ответить"))

    def get_urls(self):
        # Свой адрес идёт первым: иначе его перехватит стандартный
        # "<path:object_id>/" и «reply» уедет в форму правки объекта.
        own = [
            path(
                "<int:thread_id>/reply/",
                self.admin_site.admin_view(self.reply_view),
                name="core_thread_reply",
            )
        ]
        return own + super().get_urls()

    def reply_view(self, request, thread_id):
        thread = get_object_or_404(Thread, pk=thread_id)

        if request.method == "POST":
            form = TutorReplyForm(
                request.POST, request.FILES, student=thread.student
            )
            if form.is_valid():
                services.post_message(
                    student=thread.student,
                    author=request.user,
                    text=form.cleaned_data["text"],
                    files=form.cleaned_data["files"],
                    homework=form.cleaned_data["homework"],
                )
                self.message_user(request, _("Ответ отправлен."))
                return redirect("admin:core_thread_reply", thread_id=thread.pk)
        else:
            form = TutorReplyForm(student=thread.student)
            # Открыл ленту — значит, прочитал: счётчик непрочитанного гаснет.
            services.mark_thread_read(thread.student, request.user)

        context = {
            **self.admin_site.each_context(request),
            "title": _("Лента: %(name)s") % {"name": thread.student.full_name},
            "opts": self.model._meta,
            "thread": thread,
            "thread_messages": services.thread_messages(thread.student),
            "form": form,
        }
        return TemplateResponse(request, "admin/core/thread/reply.html", context)
