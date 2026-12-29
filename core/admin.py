"""Админка репетитора: пользователи, контент лендинга, заявки — §8 ТЗ."""

from adminsortable2.admin import SortableAdminMixin
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.contenttypes.admin import GenericTabularInline
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from core import files, notifications, services
from core.forms import (
    AdminEmailAuthenticationForm,
    AvailabilityAdminForm,
    AvailabilityExceptionAdminForm,
    CancelDaysForm,
    DurationAdminForm,
    HomeworkAdminForm,
    ResolveRescheduleForm,
    StudentCreationForm,
    TutorReplyForm,
    UserAdminForm,
)
from core.choices import LessonStatus, RequestStatus, Role
from core.models import (
    Attachment,
    Availability,
    AvailabilityException,
    CredentialItem,
    Direction,
    FaqItem,
    GalleryPhoto,
    Homework,
    Lead,
    Lesson,
    LessonSeries,
    LoginAttempt,
    Notification,
    RescheduleRequest,
    Review,
    SiteSettings,
    StudentProfile,
    Thread,
    User,
)

admin.site.site_header = _("Панель репетитора")
admin.site.site_title = _("Панель репетитора")
admin.site.index_title = _("Управление сайтом")
# Наша форма входа вместо стандартной: в ней ограничение частоты (§13 ТЗ).
admin.site.login_form = AdminEmailAuthenticationForm


class CleanPhotosMixin:
    """Стирает из новых фото лендинга место съёмки: их скачает кто угодно."""

    def get_form(self, request, obj=None, change=False, **kwargs):
        form_class = super().get_form(request, obj, change=change, **kwargs)

        class CleanForm(form_class):
            def clean(self):
                cleaned = super().clean() or self.cleaned_data
                for name, value in list(cleaned.items()):
                    # UploadedFile — только что выбранный файл. У нетронутого
                    # поля здесь лежит старое фото, его не трогаем.
                    if isinstance(value, UploadedFile):
                        try:
                            cleaned[name] = files.strip_photo(value)
                        except ValidationError as error:
                            self.add_error(name, error)
                return cleaned

        return CleanForm


@admin.register(SiteSettings)
class SiteSettingsAdmin(CleanPhotosMixin, admin.ModelAdmin):
    """Настройки в единственном экземпляре: добавлять и удалять нечего."""

    fieldsets = (
        (
            _("Общее"),
            {"fields": ("owner_name", "tutor", "is_accepting_students")},
        ),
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
            _("Акция"),
            {
                "fields": (
                    "promo_price",
                    "promo_until",
                    "promo_title_ru",
                    "promo_title_es",
                    "promo_note_ru",
                    "promo_note_es",
                )
            },
        ),
        (
            _("Контакты"),
            {
                "fields": (
                    "whatsapp_number",
                    "telegram_username",
                    "vk_url",
                    "contact_email",
                    "instagram_url",
                )
            },
        ),
    )

    def has_add_permission(self, request):
        # Запись всегда одна, кнопка «Добавить» только путала бы.
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CredentialItem)
class CredentialItemAdmin(SortableAdminMixin, admin.ModelAdmin):
    list_display = ("text_ru", "section", "period")
    list_filter = ("section",)
    search_fields = ("text_ru", "text_es")


@admin.register(Direction)
class DirectionAdmin(SortableAdminMixin, admin.ModelAdmin):
    list_display = ("title_ru", "slug", "price_hour", "price_currency")
    search_fields = ("title_ru", "title_es")
    fieldsets = (
        (
            _("Строка на главной"),
            {"fields": ("title_ru", "title_es", "text_ru", "text_es", "icon")},
        ),
        (
            _("Своя страница"),
            {
                "fields": (
                    "slug",
                    "page_title_ru",
                    "page_title_es",
                    "page_subtitle_ru",
                    "page_subtitle_es",
                    "page_text_ru",
                    "page_text_es",
                )
            },
        ),
        (
            _("Цена"),
            {
                "fields": (
                    "price_hour",
                    "price_currency",
                    "price_note_ru",
                    "price_note_es",
                )
            },
        ),
    )


@admin.register(FaqItem)
class FaqItemAdmin(SortableAdminMixin, admin.ModelAdmin):
    list_display = ("question_ru", "direction", "question_es")
    list_filter = ("direction",)
    search_fields = ("question_ru", "question_es", "answer_ru", "answer_es")


@admin.register(GalleryPhoto)
class GalleryPhotoAdmin(CleanPhotosMixin, SortableAdminMixin, admin.ModelAdmin):
    list_display = ("__str__", "image")


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "contact_type",
        "contact",
        "direction",
        "grade",
        "language",
        "created_at",
        "is_processed",
    )
    list_filter = ("is_processed", "direction", "contact_type", "language")
    search_fields = ("name", "contact", "goal")
    list_editable = ("is_processed",)
    date_hierarchy = "created_at"
    # Заявку присылает посетитель — руками её не заводим и не переписываем.
    readonly_fields = (
        "name",
        "contact",
        "contact_type",
        "direction",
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
    # Архив — не галочка: вместе с ней надо остановить серии и отвязать Telegram.
    # Этим занимаются действия в списке пользователей.
    readonly_fields = ("is_archived", "created_at", "last_login")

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
        # На форме создания профиля ещё нет — сначала заводим сам аккаунт.
        # Дальше профиль появится сам (services.ensure_student_profile), и на
        # странице правки инлайн будет уже с полями, а не пустой.
        if obj is None or obj.role != Role.STUDENT:
            return []
        return super().get_inline_instances(request, obj)

    def save_model(self, request, obj, form, change):
        if change:
            super().save_model(request, obj, form, change)
            return

        # Новому пользователю выдаём пароль и требуем сменить его при входе.
        # Открытым текстом он существует ровно здесь и ровно один раз:
        # в базе только хеш, посмотреть пароль ещё раз нельзя.
        self._show_password(request, obj, services.issue_password(obj))

    def _show_password(self, request, user, raw_password):
        self.message_user(
            request,
            _(
                "Пароль для %(email)s: %(password)s — запишите его сейчас и передайте "
                "ученику. Второй раз он не покажется. При первом входе ученик "
                "обязан сменить его."
            )
            % {"email": user.email, "password": raw_password},
            level=messages.WARNING,
        )

    @admin.action(description=_("Отправить в архив"))
    def archive(self, request, queryset):
        # Данные несовершеннолетних не удаляем, а архивируем (§13 ТЗ).
        users = list(queryset)
        done = sum(services.archive_student(user) for user in users)
        self.message_user(
            request,
            _(
                "Отправлено в архив: %(count)d. Кабинет и бот закрыты, серии "
                "остановлены, будущие уроки сняты."
            )
            % {"count": done},
        )
        if done < len(users):
            self.message_user(
                request,
                _("Пропущено: %(count)d — это репетитор или уже в архиве.")
                % {"count": len(users) - done},
                level=messages.WARNING,
            )

    @admin.action(description=_("Вернуть из архива"))
    def restore(self, request, queryset):
        done = sum(services.restore_student(user) for user in queryset)
        self.message_user(
            request,
            _(
                "Возвращено из архива: %(count)d. Серии занятий заведите заново, "
                "Telegram ученик привяжет сам."
            )
            % {"count": done},
        )

    @admin.action(description=_("Выдать новый пароль"))
    def new_password(self, request, queryset):
        # Только ученикам: себе репетитор меняет пароль в профиле, а случайно
        # отмеченная собственная строка выкинула бы его из админки.
        for user in queryset.filter(role=Role.STUDENT, is_archived=False):
            self._show_password(request, user, services.issue_password(user))

    actions = ["new_password", "archive", "restore"]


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
        # И само задание, и файлы с условием кладёт services.save_homework —
        # та же функция, что зовёт кабинет репетитора. Своего сохранения у
        # админки нет, иначе задание, заданное из двух мест, получалось бы
        # разным (§2 ТЗ).
        try:
            services.save_homework(
                obj, files=form.cleaned_data.get("files") or (), author=request.user
            )
        except ValidationError as error:
            # Форма проверяет файлы по заголовку, а оборванный файл виден
            # только при распаковке — уже здесь. Само задание при этом
            # сохранено, поэтому говорим ровно о файлах, а не роняем страницу.
            self.message_user(
                request,
                _("Задание сохранено, но файлы не приложились. %(why)s")
                % {"why": " ".join(error.messages)},
                level=messages.ERROR,
            )


@admin.register(LessonSeries)
class LessonSeriesAdmin(admin.ModelAdmin):
    """Регулярная договорённость: «каждый вторник в 17:00». §5 ТЗ.

    Уроки руками не заводятся — их строит по сериям extend_schedule. Пока у
    ученика нет ни одной серии, расписание у него пустое, и ночная задача
    ему ничего не создаст: строить не из чего.
    """

    form = DurationAdminForm
    list_display = (
        "student",
        "weekday",
        "time_local",
        "duration_minutes",
        "mode",
        "active_from",
        "active_until",
        "is_active",
        "lessons_count",
    )
    list_filter = ("is_active", "weekday", "mode", "student")
    search_fields = ("student__full_name", "student__email")
    autocomplete_fields = ["student"]
    ordering = ("student", "weekday", "time_local")

    fieldsets = (
        (None, {"fields": ("student",)}),
        (
            _("Когда"),
            {
                "fields": ("weekday", "time_local", "duration_minutes"),
                "description": _(
                    "Время местное для ученика, не ваше и не UTC: в базу оно "
                    "уйдёт пересчитанным по его часовому поясу."
                ),
            },
        ),
        (_("Где и как"), {"fields": ("mode",)}),
        (
            _("Срок действия"),
            {
                "fields": ("active_from", "active_until", "is_active"),
                "description": _(
                    "«Действует по» пусто — договорённость бессрочная. Снять "
                    "«Активна» — будущие уроки серии исчезнут, прошедшие "
                    "останутся."
                ),
            },
        ),
    )

    @admin.display(description=_("Уроков"))
    def lessons_count(self, obj):
        return obj.lessons.count()

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # Ждать ночного extend_schedule незачем: пересобираем уроки сразу,
        # тем же кодом, что и ночная задача. Прошедшие и вручную
        # перенесённые уроки apply_series_change не трогает (§5 ТЗ).
        change_result = services.apply_series_change(obj)
        self.message_user(
            request,
            _(
                "Уроки пересобраны: создано %(created)d, изменено "
                "%(updated)d, удалено %(deleted)d."
            )
            % {
                "created": change_result.created,
                "updated": change_result.updated,
                "deleted": change_result.deleted,
            },
        )
        # Админка серию не запрещает, но промолчать о занятом времени нельзя.
        overlaps = services.series_overlaps(obj)
        if overlaps:
            self.message_user(
                request,
                notifications.series_overlap(request.user, overlaps),
                messages.WARNING,
            )


@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    """Список уроков. Нужен домашке: без него нечего искать в поле «Урок»."""

    form = DurationAdminForm
    list_display = ("starts_at_utc", "student", "duration_minutes", "mode", "status")
    list_filter = ("status", "mode", "student")
    search_fields = ("student__full_name", "student__email")
    date_hierarchy = "starts_at_utc"
    autocomplete_fields = ["student"]

    @admin.action(description=_("Отметить проведёнными"))
    def mark_done(self, request, queryset):
        # Через сервис, а не queryset.update(): вместе со статусом растёт
        # счётчик занятий, а на пятом ученику предлагается оставить отзыв.
        done = self._apply(
            request,
            queryset.exclude(status=LessonStatus.DONE),
            services.mark_lesson_done,
        )
        self.message_user(request, _("Проведено: %(count)d") % {"count": done})

    def _apply(self, request, queryset, change):
        """Применить к каждому уроку. Отказ по одному не мешает остальным."""
        changed = 0
        for lesson in queryset.select_related("student"):
            try:
                change(lesson)
            except ValidationError as error:
                self.message_user(
                    request,
                    f"{lesson}: {' '.join(error.messages)}",
                    level=messages.WARNING,
                )
            else:
                changed += 1
        return changed

    @admin.action(description=_("Отменить и предупредить учеников"))
    def cancel(self, request, queryset):
        # Отмена репетитора применяется сразу, а ученику уходит уведомление
        # из очереди — молча отменять урок нельзя (§5 и §10 ТЗ).
        cancelled = self._apply(
            request,
            queryset.exclude(status=LessonStatus.CANCELLED),
            lambda lesson: services.cancel_lesson(lesson, by=Role.TUTOR),
        )
        self.message_user(request, _("Отменено: %(count)d") % {"count": cancelled})

    @admin.action(description=_("Отменить день выбранных уроков"))
    def cancel_day(self, request, queryset):
        return self._cancel_range(request, queryset, whole_week=False)

    @admin.action(description=_("Отменить неделю выбранных уроков"))
    def cancel_week(self, request, queryset):
        return self._cancel_range(request, queryset, whole_week=True)

    def _cancel_range(self, request, queryset, whole_week):
        """Отмена дня или недели: сначала показываем, что попадёт под нож.

        Действие затрагивает чужие уроки — не только отмеченные галочками, —
        поэтому промежуточная страница обязательна: на ней видно всех
        затронутых учеников и вводится причина, которая уйдёт им в уведомлении
        (§5 и §8 ТЗ).
        """
        # День считаем по календарю репетитора: он и отменяет свой день.
        days = sorted({services.tutor_local_date(x.starts_at_utc) for x in queryset})
        bounds = services.tutor_week_bounds if whole_week else services.tutor_day_bounds
        ranges = sorted({bounds(day) for day in days})
        affected = [
            lesson
            for starts_from, starts_until in ranges
            for lesson in services.planned_lessons_between(starts_from, starts_until)
        ]

        if request.POST.get("confirm"):
            form = CancelDaysForm(request.POST)
            reason = form.cleaned_data["reason"] if form.is_valid() else ""
            cancelled = sum(
                services.cancel_lessons_between(starts_from, starts_until, reason)
                for starts_from, starts_until in ranges
            )
            self.message_user(
                request, _("Отменено: %(count)d") % {"count": cancelled}
            )
            return None

        context = {
            **self.admin_site.each_context(request),
            "title": (
                _("Отменить неделю целиком?")
                if whole_week
                else _("Отменить день целиком?")
            ),
            "opts": self.model._meta,
            "days": days,
            "whole_week": whole_week,
            "affected": affected,
            "form": CancelDaysForm(),
            "action": "cancel_week" if whole_week else "cancel_day",
            # Возвращаем выбранные уроки скрытыми полями: без них админка
            # не поймёт, к чему применять действие после подтверждения.
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            "selected": request.POST.getlist(helpers.ACTION_CHECKBOX_NAME),
        }
        return TemplateResponse(request, "admin/core/lesson/cancel_days.html", context)

    actions = ["mark_done", "cancel", "cancel_day", "cancel_week"]


@admin.register(Availability)
class AvailabilityAdmin(admin.ModelAdmin):
    """Окна недели: когда репетитор готов заниматься. §8 ТЗ.

    Из этих окон нарезаются свободные слоты, которые ученик видит при
    переносе. Пока здесь пусто, свободного времени нет ни у кого и перенести
    урок некуда — это первое, что нужно заполнить на новом сервере.
    """

    form = AvailabilityAdminForm
    list_display = ("weekday", "time_from", "time_to", "mode", "location", "buffers")
    list_filter = ("weekday", "mode")
    ordering = ("weekday", "time_from")

    fieldsets = (
        (
            None,
            {
                "fields": ("weekday", "time_from", "time_to"),
                "description": _(
                    "Время в вашем часовом поясе. Ученику оно пересчитается в его."
                ),
            },
        ),
        (_("Где и как"), {"fields": ("mode", "location")}),
        (
            _("Перерывы"),
            {
                "fields": ("buffer_before_minutes", "buffer_after_minutes"),
                "description": _(
                    "Сколько свободного времени держать до и после занятия: "
                    "на дорогу и на передышку. Ученику эти минуты не предлагаются."
                ),
            },
        ),
    )

    @admin.display(description=_("Перерывы, мин"))
    def buffers(self, obj):
        return f"{obj.buffer_before_minutes} / {obj.buffer_after_minutes}"


@admin.register(AvailabilityException)
class AvailabilityExceptionAdmin(admin.ModelAdmin):
    """Отклонения от недели на конкретную дату. §8 ТЗ.

    «Не работаю» закрывает день целиком — и слоты, и ночную достройку уроков
    по сериям. «Дополнительное окно» открывает время сверх шаблона; перерывов
    у него нет, оно заводится руками под конкретный случай.
    """

    form = AvailabilityExceptionAdminForm
    list_display = ("date", "type", "time_from", "time_to", "mode", "location")
    list_filter = ("type", "mode")
    date_hierarchy = "date"
    ordering = ("-date",)

    fieldsets = (
        (None, {"fields": ("date", "type")}),
        (
            _("Только для дополнительного окна"),
            {
                "fields": ("time_from", "time_to", "mode", "location"),
                "description": _(
                    "Для «не работаю» эти поля не нужны — день закрывается целиком."
                ),
            },
        ),
    )


@admin.register(RescheduleRequest)
class RescheduleRequestAdmin(admin.ModelAdmin):
    """Очередь запросов на перенос: подтвердить или отклонить с комментарием (§8 ТЗ).

    Руками запросы не заводят и не правят: их создаёт ученик, а меняет их
    только services — там же лежит проверка занятости слота.
    """

    list_display = (
        "created_at",
        "student_name",
        "kind",
        "lesson_at",
        "wanted_at",
        "status",
        "open_link",
    )
    list_filter = ("status", "kind")
    search_fields = ("lesson__student__full_name", "student_comment")
    date_hierarchy = "created_at"
    readonly_fields = (
        "lesson",
        "kind",
        "requested_starts_at_utc",
        "student_comment",
        "status",
        "tutor_comment",
        "created_at",
        "resolved_at",
        "hold_until",
    )

    def has_add_permission(self, request):
        return False

    @admin.display(description=_("Ученик"), ordering="lesson__student__full_name")
    def student_name(self, obj):
        return obj.lesson.student.full_name

    @admin.display(description=_("Урок"), ordering="lesson__starts_at_utc")
    def lesson_at(self, obj):
        return obj.lesson.starts_at_utc

    @admin.display(description=_("Просят на"), ordering="requested_starts_at_utc")
    def wanted_at(self, obj):
        return obj.requested_starts_at_utc

    @admin.display(description=_("Решение"))
    def open_link(self, obj):
        if obj.status != RequestStatus.PENDING:
            return "—"
        url = reverse("admin:core_reschedulerequest_resolve", args=[obj.pk])
        return format_html('<a href="{}">{}</a>', url, _("Открыть и решить"))

    def get_urls(self):
        # Свой адрес идёт первым: иначе его перехватит стандартный
        # "<path:object_id>/" и «resolve» уедет в форму правки объекта.
        own = [
            path(
                "<int:request_id>/resolve/",
                self.admin_site.admin_view(self.resolve_view),
                name="core_reschedulerequest_resolve",
            )
        ]
        return own + super().get_urls()

    def resolve_view(self, request, request_id):
        """Страница одного запроса: что просят и две кнопки решения."""
        reschedule = get_object_or_404(
            RescheduleRequest.objects.select_related("lesson", "lesson__student"),
            pk=request_id,
        )
        # admin_view() спрашивает только is_staff. Штатные страницы рядом
        # проверяют ещё и право на модель, а эта решает судьбу урока —
        # значит, ей нужно право менять запрос, а не просто пропуск в админку.
        if not self.has_change_permission(request, reschedule):
            raise PermissionDenied
        form = ResolveRescheduleForm(request.POST or None)

        if request.method == "POST" and form.is_valid():
            approved = "approve" in request.POST
            try:
                services.resolve_reschedule(
                    reschedule, approved, tutor_comment=form.cleaned_data["comment"]
                )
            except ValidationError as error:
                # Чаще всего это гонка за слот: пока запрос ждал, время заняли.
                self.message_user(
                    request, " ".join(error.messages), level=messages.ERROR
                )
            else:
                self.message_user(
                    request,
                    _("Перенос подтверждён.") if approved else _("Запрос отклонён."),
                )
            return redirect("admin:core_reschedulerequest_resolve", request_id=reschedule.pk)

        context = {
            **self.admin_site.each_context(request),
            "title": _("Запрос от %(name)s")
            % {"name": reschedule.lesson.student.full_name},
            "opts": self.model._meta,
            "request_object": reschedule,
            "is_pending": reschedule.status == RequestStatus.PENDING,
            "form": form,
        }
        return TemplateResponse(
            request, "admin/core/reschedulerequest/resolve.html", context
        )

    @admin.action(description=_("Подтвердить перенос"))
    def approve(self, request, queryset):
        """Подтвердить пачкой. Занятые слоты пропускаются с объяснением."""
        approved = 0
        for reschedule in queryset.filter(status=RequestStatus.PENDING):
            try:
                services.resolve_reschedule(reschedule, approved=True)
            except ValidationError as error:
                self.message_user(
                    request,
                    f"{reschedule}: {' '.join(error.messages)}",
                    level=messages.ERROR,
                )
            else:
                approved += 1
        self.message_user(request, _("Подтверждено: %(count)d") % {"count": approved})

    actions = ["approve"]


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    """Отзывы: публикация и подпись на сайте (§8 ТЗ).

    Текст, оценку и автора репетитор не правит — это чужие слова. Меняются
    только три вещи: публиковать ли, под какой подписью и прятать ли имя.
    """

    list_display = (
        "created_at",
        "student",
        "rating",
        "author_role",
        "is_anonymous",
        "is_published",
        "display_signature",
    )
    list_display_links = ("created_at", "student")
    list_filter = ("is_published", "rating", "author_role", "language")
    list_editable = ("is_published", "display_signature")
    search_fields = ("student__full_name", "student__email", "text")
    date_hierarchy = "created_at"
    actions = ["publish", "unpublish"]
    readonly_fields = ("student", "rating", "text", "author_role", "language", "created_at")
    fields = (
        "student",
        "created_at",
        "rating",
        "author_role",
        "language",
        "text",
        "is_anonymous",
        "display_signature",
        "is_published",
    )

    def has_add_permission(self, request):
        # Отзыв пишет ученик — из кабинета или из бота, но не репетитор за него.
        return False

    @admin.action(description=_("Опубликовать на сайте"))
    def publish(self, request, queryset):
        count = queryset.update(is_published=True)
        self.message_user(
            request,
            _("Опубликовано отзывов: %(count)d.") % {"count": count},
            messages.SUCCESS,
        )

    @admin.action(description=_("Снять с публикации"))
    def unpublish(self, request, queryset):
        count = queryset.update(is_published=False)
        self.message_user(
            request,
            _("Снято с публикации: %(count)d.") % {"count": count},
            messages.SUCCESS,
        )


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
        # Здесь видна вся личная переписка с учеником и отсюда же уходит ответ
        # от имени репетитора. Право на просмотр не годится: даже открытие
        # страницы гасит счётчик непрочитанного, то есть меняет ленту.
        if not self.has_change_permission(request, thread):
            raise PermissionDenied

        if request.method == "POST":
            form = TutorReplyForm(
                request.POST, request.FILES, student=thread.student
            )
            if form.is_valid():
                # Та же функция, что зовут чаты в кабинете и ответ реплаем
                # в боте: ответ по домашке всюду означает «проверено» (§2 ТЗ).
                services.reply_in_thread(
                    student=thread.student,
                    tutor=request.user,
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
