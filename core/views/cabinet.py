"""Кабинет ученика. Всё под логином, каждый объект — только свой (§13 ТЗ)."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView, FormView, TemplateView, UpdateView

from core import files as files_module
from core import services
from core.access import OwnObjectMixin, own_object_or_404
from core.forms import (
    QUICK_TIMEZONES,
    CancelForm,
    MessageForm,
    ProfileForm,
    RescheduleForm,
    ReviewForm,
)
from core.models import Attachment, Homework, Lesson
from core.views.language import apply_language


class CabinetHomeView(LoginRequiredMixin, TemplateView):
    """Главная кабинета: ближайший урок и что задано (§7 ТЗ)."""

    template_name = "cabinet/home.html"

    def dispatch(self, request, *args, **kwargs):
        # У репетитора свой кабинет (§16 ТЗ), а после входа все попадают
        # сюда. Без этого он оказывался в кабинете ученика, где у него нет
        # ни уроков, ни домашек, — то есть на пустой странице.
        if request.user.is_authenticated and request.user.is_tutor:
            return redirect("tutor_home")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        lesson = services.next_lesson(self.request.user)
        context["next_lesson"] = lesson
        context["location"] = services.lesson_location(lesson) if lesson else ""
        context["homeworks"] = services.current_homework(self.request.user)
        context["progress"] = services.student_progress(self.request.user)
        # Плашка сверху, если репетитор ответил, а ученик ещё не читал (§7 ТЗ).
        context["unread"] = services.unread_for_student(self.request.user)
        # События из очереди для тех, у кого нет Telegram: им те же самые
        # уведомления показываются плашками (§10 ТЗ). Гасим сразу после
        # отрисовки — плашка висит до первого показа, а не вечно.
        context["notifications"] = services.cabinet_notifications(self.request.user)
        services.mark_notifications_seen(self.request.user)
        return context


# Сколько прошедших уроков показываем сразу. Ученику нужен последний урок, а
# не вся история: остальное открывается кнопкой «Показать ещё», по столько же.
PAST_PAGE = 3


def _past_page(student, offset=0):
    """Страница прошедших уроков и признак «дальше ещё есть».

    Берём на один урок больше, чем покажем: лишний нужен только чтобы понять,
    рисовать ли кнопку. Отдельный count() ради этого — лишний запрос.
    """
    lessons = list(services.past_lessons(student, limit=PAST_PAGE + 1, offset=offset))
    return {
        "past": lessons[:PAST_PAGE],
        "past_has_more": len(lessons) > PAST_PAGE,
        "past_next_offset": offset + PAST_PAGE,
    }


class ScheduleView(LoginRequiredMixin, TemplateView):
    """Расписание: четыре недели вперёд и прошедшие уроки ниже."""

    template_name = "cabinet/schedule.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["weeks"] = services.schedule_weeks(self.request.user)
        # Табличка абонемента: прошло, осталось, когда платить (§17 ТЗ).
        context["balance"] = services.subscription_balance(self.request.user)
        context["lessons_done"] = services.lessons_done(self.request.user)
        context.update(_past_page(self.request.user))
        # Отменённые уроки в расписание не попадают, но пока их можно вернуть,
        # до карточки нужен путь (§5 ТЗ).
        context["undoable"] = services.undoable_lessons(self.request.user)
        return context


@login_required
def past_lessons_page(request):
    """Следующие три прошедших урока. Догружает HTMX по кнопке «Показать ещё».

    Уроки берутся только свои: past_lessons всегда сужает выборку по ученику,
    и номер страницы в адресе ничего в этом изменить не может (§13 ТЗ).
    """
    try:
        offset = max(0, int(request.GET.get("offset", 0)))
    except ValueError:
        offset = 0
    return render(
        request,
        "cabinet/partials/past_lessons.html",
        _past_page(request.user, offset=offset),
    )


class LessonView(LoginRequiredMixin, OwnObjectMixin, DetailView):
    """Карточка урока. Чужой урок сюда не откроется — его просто не найдут."""

    model = Lesson
    template_name = "cabinet/lesson.html"
    context_object_name = "lesson"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["location"] = services.lesson_location(self.object)
        context["homeworks"] = self.object.homeworks.all()
        # Кнопки «Перенести» и «Отменить» показываем, только пока ими можно
        # пользоваться. Прятать кнопку — не защита, поэтому те же правила
        # ещё раз проверяются в services (§5 и §13 ТЗ).
        context["can_change"] = services.can_change_lesson(self.object)
        context["can_undo"] = services.can_undo_cancel(self.object)
        context["request_pending"] = services.pending_request(self.object)
        return context


class RescheduleView(LoginRequiredMixin, FormView):
    """Выбор нового времени для урока. Список свободных слотов на две недели."""

    form_class = RescheduleForm
    template_name = "cabinet/reschedule.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            # Чужой урок сюда не попадёт: выборка сужена по владельцу.
            self.lesson = own_object_or_404(
                request.user, Lesson.objects.all(), pk=kwargs["pk"]
            )
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["slots"] = self.slots
        return kwargs

    @cached_property
    def slots(self):
        return services.reschedule_options(self.lesson)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["lesson"] = self.lesson
        context["days"] = _slots_by_day(self.slots)
        context["request_pending"] = services.pending_request(self.lesson)
        context["can_change"] = services.can_change_lesson(self.lesson)
        return context

    def form_valid(self, form):
        try:
            services.request_move(
                self.lesson,
                form.cleaned_data["slot"],
                comment=form.cleaned_data["comment"],
            )
        except ValidationError as error:
            # Между показом слотов и нажатием кнопки могло измениться всё:
            # и занятость времени, и срок до урока.
            form.add_error(None, error)
            return self.form_invalid(form)

        messages.success(
            self.request,
            _("Запрос отправлен. Репетитор подтвердит или предложит другое время."),
        )
        return redirect("lesson", pk=self.lesson.pk)


def _slots_by_day(slots):
    """Слоты, сгруппированные по местным суткам ученика: [(дата, [слоты])]."""
    days = {}
    for slot in slots:
        days.setdefault(slot.starts_at.date(), []).append(slot)
    return sorted(days.items())


@login_required
def lesson_cancel(request, pk):
    """Отмена урока учеником: сначала переспрашиваем, потом отменяем (§5 ТЗ).

    Отмена применяется сразу и сразу видна репетитору, поэтому шага
    подтверждения ей полагается столько же, сколько в боте и сколько у
    массовой отмены в админке: раньше кабинет отменял урок первым же POST'ом,
    и одно и то же действие вело себя по-разному в двух местах.

    GET показывает вопрос и ничего не меняет. Отменяет только POST с явным
    «confirm» — тот, что уходит с этой страницы: случайно отправленная форма
    расписание не трогает.
    """
    lesson = own_object_or_404(request.user, Lesson.objects.all(), pk=pk)
    form = CancelForm(request.POST or None)

    if request.method == "POST" and "confirm" in request.POST:
        comment = form.cleaned_data["comment"] if form.is_valid() else ""
        try:
            services.cancel_by_student(lesson, comment=comment)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(
                request,
                _("Урок отменён. Пока до него больше суток, отмену можно вернуть."),
            )
        return redirect("lesson", pk=lesson.pk)

    return render(
        request,
        "cabinet/lesson_cancel.html",
        {
            # Правило «не позже чем за сутки» ещё раз проверит services —
            # прятать кнопку защитой не считается (§5 и §13 ТЗ).
            "lesson": lesson,
            "form": form,
            "can_change": services.can_change_lesson(lesson),
        },
    )


@login_required
def lesson_undo_cancel(request, pk):
    """Отмена отмены, пока до урока больше суток и слот свободен (§5 ТЗ)."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    lesson = own_object_or_404(request.user, Lesson.objects.all(), pk=pk)
    try:
        services.undo_cancel(lesson)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, _("Урок вернули в расписание."))
    return redirect("lesson", pk=lesson.pk)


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
        # Код привязки кладёт сюда telegram_connect через сессию. Показывается
        # он ровно один раз: обновил страницу — код со страницы ушёл, но в базе
        # ещё живёт свои 15 минут, так что отправить его боту всё ещё можно.
        context["link_code"] = self.request.session.pop("telegram_link_code", "")
        context["quick_timezones"] = QUICK_TIMEZONES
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
        try:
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
        except ValidationError as error:
            # Упёрлись в ограничение частоты. Текст готовит services.
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        messages.success(self.request, _("Отправлено."))
        return super().form_valid(form)


class ReviewView(LoginRequiredMixin, FormView):
    """Отзыв. Доступен всегда, автоматически предлагается после 5 уроков (§7 ТЗ).

    Отправленное редактировать и удалять нельзя, поэтому прошлые отзывы
    показываются рядом с формой просто текстом.
    """

    form_class = ReviewForm
    template_name = "cabinet/review.html"
    success_url = reverse_lazy("review")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["reviews"] = services.student_reviews(self.request.user)
        return context

    def form_valid(self, form):
        try:
            services.create_review(
                student=self.request.user,
                rating=form.cleaned_data["rating"],
                text=form.cleaned_data["text"],
                author_role=form.cleaned_data["author_role"],
                is_anonymous=form.cleaned_data["is_anonymous"],
            )
        except ValidationError as error:
            # messages, а не сам error: full_clean() отдаёт словарь «поле → ошибки»,
            # а в форме кабинета таких полей может и не быть.
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        messages.success(
            self.request,
            _("Спасибо, отзыв отправлен."),
        )
        return super().form_valid(form)


@login_required
def attachment_download(request, pk):
    """Отдать файл, проверив права. Напрямую из media ничего не отдаётся (§13 ТЗ).

    Файл течёт через Django и на сервере: nginx папку с работами учеников не
    видит вовсе, ошибка в его настройке их не откроет. Медленного получателя
    ждёт nginx, а не рабочий процесс сайта: ответ он забирает в свой буфер.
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
        # Имя чистим ещё раз, хотя оно чистится при загрузке: перевод строки
        # в нём ломает заголовок Content-Disposition, и скачивание падает
        # в 500. Записи, загруженные до этой проверки, тоже должны отдаваться.
        filename=files_module.display_name(attachment.original_name),
    )


@login_required
def telegram_connect(request):
    """Выдать код привязки Telegram или отвязать чат.

    Кнопка в профиле. POST, а не ссылка: и выдача кода, и отвязка меняют
    состояние, по GET такое делать нельзя. Код — только вместе с паролем.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    if request.POST.get("action") == "unlink":
        services.unlink_telegram(request.user)
        messages.success(request, _("Telegram отключён."))
        return redirect("profile")

    try:
        link = services.request_telegram_code(
            request.user, request.POST.get("password", "")
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("profile")
    # Код едет в сессию, а не в messages: плашкой он теряется в строке текста,
    # а на странице профиля из него получается крупный блок, который жмётся
    # одним касанием. Из сессии его заберёт и сотрёт та же страница профиля.
    request.session["telegram_link_code"] = link.code
    return redirect("profile")
