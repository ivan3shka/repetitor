"""Кабинет ученика. Всё под логином, каждый объект — только свой (§13 ТЗ)."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView, FormView, TemplateView, UpdateView

from core import services
from core.access import OwnObjectMixin
from core.forms import MessageForm, ProfileForm
from core.models import Attachment, Homework, Lesson
from core.views.language import apply_language


class CabinetHomeView(LoginRequiredMixin, TemplateView):
    """Главная кабинета: ближайший урок и что задано (§7 ТЗ)."""

    template_name = "cabinet/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        lesson = services.next_lesson(self.request.user)
        context["next_lesson"] = lesson
        context["location"] = services.lesson_location(lesson) if lesson else ""
        context["homeworks"] = services.current_homework(self.request.user)
        # Плашка сверху, если репетитор ответил, а ученик ещё не читал (§7 ТЗ).
        context["unread"] = services.unread_for_student(self.request.user)
        # События из очереди для тех, у кого нет Telegram: им те же самые
        # уведомления показываются плашками (§10 ТЗ). Гасим сразу после
        # отрисовки — плашка висит до первого показа, а не вечно.
        context["notifications"] = list(
            services.cabinet_notifications(self.request.user)
        )
        services.mark_notifications_seen(self.request.user)
        return context


class ScheduleView(LoginRequiredMixin, TemplateView):
    """Расписание: четыре недели вперёд и прошедшие уроки ниже."""

    template_name = "cabinet/schedule.html"

    # Сколько прошедших уроков показываем. Дальше в прошлое ученику не нужно,
    # а список не должен расти без конца.
    PAST_LIMIT = 20

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["weeks"] = services.schedule_weeks(self.request.user)
        context["past"] = services.past_lessons(
            self.request.user, limit=self.PAST_LIMIT
        )
        return context


class LessonView(LoginRequiredMixin, OwnObjectMixin, DetailView):
    """Карточка урока. Чужой урок сюда не откроется — его просто не найдут."""

    model = Lesson
    template_name = "cabinet/lesson.html"
    context_object_name = "lesson"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["location"] = services.lesson_location(self.object)
        context["homeworks"] = self.object.homeworks.all()
        return context


class ProfileView(LoginRequiredMixin, UpdateView):
    """Профиль: имя, язык, пояс. Ссылка на смену пароля — рядом."""

    form_class = ProfileForm
    template_name = "cabinet/profile.html"
    success_url = reverse_lazy("profile")

    def get_object(self, queryset=None):
        # Правим только себя. Никакого pk в адресе нет и быть не должно.
        return self.request.user

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Ссылка на чат с ботом. Пусто — значит, бот ещё не заведён.
        context["bot_username"] = settings.TELEGRAM_BOT_USERNAME
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, _("Сохранено."))
        return apply_language(response, self.object.language)


@login_required
def detect_timezone(request):
    """Принять часовой пояс от браузера при первом входе.

    Кабинет присылает сюда результат Intl.DateTimeFormat(). Ответ пустой:
    странице от него ничего не нужно.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    services.remember_timezone(request.user, request.POST.get("timezone", ""))
    return HttpResponse(status=204)


class HomeworkListView(LoginRequiredMixin, TemplateView):
    """Домашки списком: что задано, срок, сдано или нет, проверено или нет."""

    template_name = "cabinet/homework_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["cards"] = services.homework_cards(self.request.user)
        return context


class HomeworkView(LoginRequiredMixin, OwnObjectMixin, DetailView):
    """Карточка домашки: текст, файлы от репетитора, что уже отправлено."""

    model = Homework
    # Домашка принадлежит ученику не напрямую, а через урок.
    owner_field = "lesson__student"
    template_name = "cabinet/homework.html"
    context_object_name = "homework"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["card"] = services.homework_card(self.object)
        context["messages_list"] = self.object.messages.select_related(
            "author"
        ).prefetch_related("attachments")
        return context


class FeedbackView(LoginRequiredMixin, FormView):
    """Лента обратной связи ученика: одна на всех, и с сайта, и из бота."""

    form_class = MessageForm
    template_name = "cabinet/feedback.html"
    success_url = reverse_lazy("feedback")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["student"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Открыл ленту — значит, прочитал. Счётчик обнуляем до отрисовки,
        # иначе плашка «есть ответ» повисит до следующей страницы.
        services.mark_thread_read(self.request.user, self.request.user)
        context["thread_messages"] = services.thread_messages(self.request.user)
        return context

    def form_valid(self, form):
        services.post_message(
            student=self.request.user,
            author=self.request.user,
            text=form.cleaned_data["text"],
            files=form.cleaned_data["files"],
            homework=form.cleaned_data["homework"],
            # Файл, присланный к конкретной домашке, — это сдача работы.
            is_submission=bool(
                form.cleaned_data["homework"] and form.cleaned_data["files"]
            ),
        )
        messages.success(self.request, _("Отправлено."))
        return super().form_valid(form)


@login_required
def attachment_download(request, pk):
    """Отдать файл, проверив права. Напрямую из media ничего не отдаётся (§13 ТЗ).

    Файл течёт через Django. Когда перед сайтом встанет nginx, это место
    заменяется на X-Accel-Redirect: проверка прав остаётся здесь, а байты
    начинает отдавать nginx.
    """
    attachment = get_object_or_404(
        Attachment.objects.select_related("content_type"), pk=pk
    )
    if not services.can_read_attachment(request.user, attachment):
        # 404, а не 403: существование чужого файла — тоже не наше дело.
        raise Http404
    return FileResponse(
        attachment.file.open("rb"),
        content_type=attachment.mime or "application/octet-stream",
        filename=attachment.original_name,
    )


@login_required
def telegram_connect(request):
    """Выдать код привязки Telegram или отвязать чат.

    Кнопка в профиле. POST, а не ссылка: и выдача кода, и отвязка меняют
    состояние, по GET такое делать нельзя.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    if request.POST.get("action") == "unlink":
        services.unlink_telegram(request.user)
        messages.success(request, _("Telegram отключён."))
        return redirect("profile")

    link = services.issue_telegram_code(request.user)
    # Код показывается один раз, на той же странице профиля: хранить его
    # в сессии дольше незачем — просроченный всё равно не подойдёт.
    messages.success(
        request,
        _("Код для бота: %(code)s. Отправьте его боту в течение 15 минут.")
        % {"code": link.code},
    )
    return redirect("profile")
