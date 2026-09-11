"""Кабинет репетитора. §16 ТЗ.

Вьюхи здесь только собирают данные из ``services`` и отдают их шаблону.
Своей логики у кабинета нет: те же функции читают сводка в боте и админка,
и расходиться этим ответам нельзя (§2 ТЗ).

Доступ один на весь раздел — TutorOnlyMixin. Проверка роли не размазана по
вьюхам: забыть её в одной из них было бы слишком легко (§13 ТЗ).
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, TemplateView, View

from core import services
from core.access import TutorOnlyMixin
from core.forms import (
    HomeworkCheckForm,
    TutorChatForm,
    TutorHomeworkForm,
    TutorNotesForm,
)
from core.models import Homework


class TutorHomeView(TutorOnlyMixin, TemplateView):
    """«Сегодня»: запросы на решение, уроки на два дня, непрочитанное, несданное."""

    template_name = "cabinet/tutor/today.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Запросы — первым делом: пока репетитор молчит, у ученика в
        # расписании висит неясность, а слот держится и никому не достаётся.
        context["requests"] = services.pending_requests()
        # Два дня: сегодня и завтра. День считается по поясу репетитора —
        # вечерний урок иначе уезжает во «вчера» (§15 ТЗ).
        days = services.tutor_schedule(days=2)
        context["today"] = days[0]
        context["tomorrow"] = days[1]
        context["unread"] = services.unread_threads()
        context["debts"] = services.overdue_homework()
        return context


class TutorResolveView(TutorOnlyMixin, View):
    """Решение по запросу на перенос прямо с экрана «Сегодня». §16 ТЗ.

    Только POST: решение меняет расписание и уходит уведомлением ученику,
    по ссылке такое делать нельзя. Кнопок две, и различаются они именем в
    POST — так же, как на странице запроса в админке.

    Своей логики здесь нет: занятость слота, статус урока и уведомление
    ученику — всё внутри services.resolve_reschedule, в одной транзакции.
    Кабинет, админка и бот зовут её одну (§2 ТЗ).
    """

    def post(self, request, pk):
        reschedule = services.get_reschedule_request(pk)
        if reschedule is None:
            raise Http404

        approved = "approve" in request.POST
        try:
            services.resolve_reschedule(
                reschedule,
                approved,
                # Комментарий читается из POST без формы: на экране таких
                # полей столько же, сколько запросов в очереди, и одна форма
                # на всех выдала бы всем строкам одинаковый id. Проверять в
                # нём нечего — это свободный текст, который увидит ученик.
                tutor_comment=request.POST.get("comment", ""),
            )
        except ValidationError as error:
            # Чаще всего это гонка за слот: пока запрос ждал, время заняли.
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(
                request,
                _("Перенос подтверждён.") if approved else _("Запрос отклонён."),
            )
        return redirect("tutor_home")


class TutorSectionView(TutorOnlyMixin, TemplateView):
    """Раздел, которого ещё нет.

    Каркас выкладывается целиком, а экраны появляются по одному, поэтому
    пустой раздел — это не дырка в навигации, а страница, которая честно
    говорит, что она пока умеет, и уводит туда, где то же самое уже работает:
    в админку. Убирается вместе с появлением настоящего экрана.
    """

    template_name = "cabinet/tutor/section_stub.html"

    # Заголовок, одна строка про будущий экран и ссылки в админку:
    # список пар (подпись, адрес).
    heading = ""
    summary = ""
    admin_links = ()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["heading"] = self.heading
        context["summary"] = self.summary
        context["admin_links"] = self.admin_links
        return context


class TutorStudentsView(TutorOnlyMixin, TemplateView):
    """Список учеников: активные списком, архивные ниже отдельно. §16 ТЗ."""

    template_name = "cabinet/tutor/students.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["active"], context["archived"] = services.students_overview()
        return context


class TutorStudentView(TutorOnlyMixin, TemplateView):
    """Карточка ученика: всё про одного человека на одной странице. §16 ТЗ.

    POST здесь один — сохранение заметок. Всё остальное на странице это
    ссылки: в ленту, в админку за новым уроком и новым заданием.
    """

    template_name = "cabinet/tutor/student.html"

    @cached_property
    def student(self):
        """Ученик из адреса. Архивный тоже открывается, чужая роль — нет.

        Читается только внутри get и post, то есть уже после проверки роли
        в TutorOnlyMixin.dispatch: ни один запрос в базу не случается раньше
        неё (§13 ТЗ).
        """
        student = services.any_student(self.kwargs["pk"])
        if student is None:
            raise Http404
        return student

    def post(self, request, *args, **kwargs):
        form = TutorNotesForm(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(notes_form=form))
        services.save_student_notes(self.student, form.cleaned_data["my_notes"])
        messages.success(request, _("Заметки сохранены."))
        return redirect("tutor_student", pk=self.student.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        card = services.student_card(self.student)
        context["card"] = card
        # Форма могла прийти сюда из post с ошибками — тогда она уже в kwargs
        # и перетирать её тем, что лежит в базе, нельзя.
        context.setdefault(
            "notes_form",
            TutorNotesForm(
                initial={"my_notes": card.profile.my_notes if card.profile else ""}
            ),
        )
        return context


class TutorCalendarView(TutorSectionView):
    heading = _("Календарь")
    summary = _(
        "Все уроки сразу, а не по одному ученику: сетка месяца и неделя "
        "по часам вместе с окнами доступности."
    )
    admin_links = ((_("Уроки в админке"), reverse_lazy("admin:core_lesson_changelist")),)


class TutorAvailabilityView(TutorSectionView):
    heading = _("Расписание")
    summary = _(
        "Мои окна недели и исключения: посмотреть, добавить, убрать — и "
        "увидеть, что из них получается после применения исключений."
    )
    admin_links = (
        (_("Окна недели"), reverse_lazy("admin:core_availability_changelist")),
        (
            _("Исключения"),
            reverse_lazy("admin:core_availabilityexception_changelist"),
        ),
    )


# --- Чаты. §16 ТЗ -------------------------------------------------------------


class TutorChatsView(TutorOnlyMixin, TemplateView):
    """Список лент: сверху те, где есть непрочитанное. §16 ТЗ."""

    template_name = "cabinet/tutor/chats.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["rows"] = services.chat_rows()
        return context


class TutorChatView(TutorOnlyMixin, FormView):
    """Переписка с учеником и ответ с файлами. §16 ТЗ.

    Это та же самая лента, что ученик видит в кабинете и в боте: другого
    места для сообщений в проекте нет (§3 ТЗ). Поэтому и отправка — общая
    services.reply_in_thread, а не своя запись в базу.
    """

    form_class = TutorChatForm
    template_name = "cabinet/tutor/chat.html"

    @cached_property
    def student(self):
        """Ученик из адреса. Читается уже после проверки роли в dispatch."""
        student = services.any_student(self.kwargs["pk"])
        if student is None:
            raise Http404
        return student

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["student"] = self.student
        return kwargs

    def get_success_url(self):
        return reverse("tutor_chat", args=[self.student.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Открыл ленту — значит, прочитал: счётчик гаснет до отрисовки, иначе
        # лента осталась бы в «Непрочитанных» до следующей страницы. Ровно то
        # же делает страница ленты в админке и ответ реплаем в боте.
        services.mark_thread_read(self.student, self.request.user)
        context["student"] = self.student
        context["thread_messages"] = services.thread_messages(self.student)
        return context

    def form_valid(self, form):
        try:
            services.reply_in_thread(
                student=self.student,
                tutor=self.request.user,
                text=form.cleaned_data["text"],
                files=form.cleaned_data["files"],
                homework=form.cleaned_data["homework"],
            )
        except ValidationError as error:
            # Сюда доходит только сломанный файл: текст проверила форма,
            # а ограничение частоты репетитора не касается.
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        messages.success(self.request, _("Отправлено."))
        return super().form_valid(form)


# --- Домашние задания. §16 ТЗ -------------------------------------------------


class TutorHomeworkQueueView(TutorOnlyMixin, TemplateView):
    """Домашки списком: ждут проверки, не сданы, ещё в работе. §16 ТЗ.

    Фильтр по ученику — тот же список, суженный до одного человека. Номер
    приходит в адресе, непонятный просто не сужает ничего: показывать
    пятисотку из-за кривой ссылки не за что.
    """

    template_name = "cabinet/tutor/homework_queue.html"

    @cached_property
    def student(self):
        try:
            pk = int(self.request.GET.get("student", ""))
        except (TypeError, ValueError):
            return None
        return services.any_student(pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["queue"] = services.homework_queue(student=self.student)
        context["student"] = self.student
        context["students"] = services.active_students()
        return context


class TutorHomeworkCreateView(TutorOnlyMixin, FormView):
    """Новое задание к уроку: текст, файлы и срок. §8 и §16 ТЗ.

    Ученик приходит адресом, а урок выбирается из его уроков: домашку задают
    к уроку, а не человеку, и искать его в общем списке всех уроков всех
    учеников не приходится.
    """

    form_class = TutorHomeworkForm
    template_name = "cabinet/tutor/homework_form.html"

    @cached_property
    def student(self):
        student = services.any_student(self.kwargs["pk"])
        if student is None:
            raise Http404
        return student

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["student"] = self.student
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["student"] = self.student
        return context

    def form_valid(self, form):
        homework = Homework(
            lesson=form.cleaned_data["lesson"],
            text=form.cleaned_data["text"],
            # В базе UTC. Наивное время из поля формы перевёл в него сам
            # DateTimeField — по поясу репетитора, включённому на запрос.
            due_at_utc=form.cleaned_data["due_at"],
        )
        try:
            services.save_homework(
                homework,
                files=form.cleaned_data["files"],
                author=self.request.user,
            )
        except ValidationError as error:
            # Задание уже сохранено: откатывать его из-за оборванного файла
            # хуже, чем сказать про файлы отдельно. Так же отвечает админка.
            messages.error(
                self.request,
                _("Задание сохранено, но файлы не приложились. %(why)s")
                % {"why": " ".join(error.messages)},
            )
        else:
            messages.success(self.request, _("Задание сохранено."))
        return redirect("tutor_homework_card", pk=homework.pk)


class TutorHomeworkView(TutorOnlyMixin, FormView):
    """Карточка домашки и проверка работы. §16 ТЗ.

    Проверка — это не галочка, а ответ репетитора по этой домашке: он уходит
    ученику событием «домашка проверена» и им же делает задание проверенным
    (§10 ТЗ). Ровно то же самое получается из ответа реплаем в боте с
    пометкой «#дз» и из ленты в админке с выбранной домашкой.
    """

    form_class = HomeworkCheckForm
    template_name = "cabinet/tutor/homework.html"

    @cached_property
    def homework(self):
        homework = services.get_homework(self.kwargs["pk"])
        if homework is None:
            raise Http404
        return homework

    def get_success_url(self):
        return reverse("tutor_homework_card", args=[self.homework.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["homework"] = self.homework
        context["card"] = services.homework_card(self.homework)
        context["student"] = self.homework.lesson.student
        context["homework_messages"] = services.homework_messages(self.homework)
        return context

    def form_valid(self, form):
        try:
            services.reply_in_thread(
                student=self.homework.lesson.student,
                tutor=self.request.user,
                text=form.cleaned_data["text"],
                files=form.cleaned_data["files"],
                homework=self.homework,
            )
        except ValidationError as error:
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        messages.success(self.request, _("Проверено, ученику ушло."))
        return super().form_valid(form)
