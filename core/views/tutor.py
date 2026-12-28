"""Кабинет репетитора. §16 ТЗ.

Вьюхи здесь только собирают данные из ``services`` и отдают их шаблону.
Своей логики у кабинета нет: те же функции читают сводка в боте и админка,
и расходиться этим ответам нельзя (§2 ТЗ).

Доступ один на весь раздел — TutorOnlyMixin. Проверка роли не размазана по
вьюхам: забыть её в одной из них было бы слишком легко (§13 ТЗ).
"""

from datetime import date, datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, TemplateView, View

from core import services
from core.access import TutorOnlyMixin
from core.choices import Role, Weekday
from core.forms import (
    DATETIME_LOCAL,
    HomeworkCheckForm,
    TutorCancelForm,
    TutorChatForm,
    TutorExceptionForm,
    TutorHomeworkForm,
    TutorLessonForm,
    TutorLessonMoveForm,
    TutorLessonNotesForm,
    TutorNotesForm,
    TutorSeriesForm,
    TutorSubscriptionForm,
    TutorWindowForm,
)
from core.models import Homework


# Больше наложений на экране не нужно: разбирают их по одному, с ближайшего.
OVERLAPS_SHOWN = 10


class TutorHomeView(TutorOnlyMixin, TemplateView):
    """«Сегодня»: запросы на решение, уроки на два дня, непрочитанное, несданное."""

    template_name = "cabinet/tutor/today.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Запросы — первым делом: пока репетитор молчит, у ученика в
        # расписании висит неясность, а слот держится и никому не достаётся.
        context["requests"] = services.pending_requests()
        # Без отметки урок не попадёт в абонемент (§17 ТЗ).
        context["unmarked"] = services.unmarked_lessons()
        context["overlaps"] = services.overlapping_lessons()[:OVERLAPS_SHOWN]
        # Два дня: сегодня и завтра. День считается по поясу репетитора —
        # вечерний урок иначе уезжает во «вчера» (§15 ТЗ).
        days = services.tutor_schedule(days=2)
        context["today"] = days[0]
        context["tomorrow"] = days[1]
        context["unread"] = services.unread_threads()
        context["debts"] = services.overdue_homework()
        # То, что не дошло в Telegram: заявки, отзывы, сообщения о сбоях.
        context["notifications"] = services.cabinet_notifications(self.request.user)
        services.mark_notifications_seen(self.request.user)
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
        # Что стало с уроками после последней правки серии, если она только
        # что была. Показывается один раз — как разница по слотам в разделе
        # расписания (§16 ТЗ).
        context["change"] = _pop_series_change(self.request)
        # Форма могла прийти сюда из post с ошибками — тогда она уже в kwargs
        # и перетирать её тем, что лежит в базе, нельзя.
        context.setdefault(
            "notes_form",
            TutorNotesForm(
                initial={"my_notes": card.profile.my_notes if card.profile else ""}
            ),
        )
        return context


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


# --- Календарь и уроки. §16 ТЗ ------------------------------------------------


class TutorCalendarView(TutorOnlyMixin, TemplateView):
    """Календарь: неделя по часам и месяц точками. §16 ТЗ.

    По умолчанию неделя — на неё смотрят каждый день, а месяц отвечает на
    редкий вопрос «когда я вообще занят» и подробностей не показывает.

    Вид и дата приходят в адресе, чтобы ссылка на «ту самую неделю» работала
    и её можно было положить в закладки. Непонятную дату молча заменяем на
    сегодня: показывать пятисотку из-за кривой ссылки не за что.
    """

    template_name = "cabinet/tutor/calendar.html"

    @cached_property
    def anchor(self):
        """Дата, вокруг которой строится вид. None — значит сегодня."""
        try:
            return date.fromisoformat(self.request.GET.get("date", ""))
        except ValueError:
            return None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        is_month = self.request.GET.get("view") == "month"
        context["is_month"] = is_month
        if is_month:
            context["month"] = services.tutor_calendar_month(self.anchor)
        else:
            context["week"] = services.tutor_calendar_week(self.anchor)
        return context


class TutorStudentPasswordView(TutorOnlyMixin, View):
    """Выдать ученику новый пароль. Только POST: старый сразу перестаёт работать."""

    def post(self, request, pk):
        student = services.get_student(pk)
        if student is None:
            raise Http404
        had_telegram = student.telegram_id is not None
        raw_password = services.issue_password(student)
        messages.success(
            request,
            _(
                "Новый пароль для %(email)s: %(password)s — запишите его сейчас и "
                "передайте ученику. Второй раз он не покажется. При входе ученик "
                "придумает свой."
            )
            % {"email": student.email, "password": raw_password},
        )
        if had_telegram:
            messages.info(
                request,
                _("Telegram у ученика отключился. Пусть подключит его снова в профиле."),
            )
        return redirect("tutor_student", pk=pk)


class TutorLessonMixin(TutorOnlyMixin):
    """Урок из адреса. Общая часть карточки, переноса и отмены.

    Сужать выборку по владельцу здесь не надо: владелец всех уроков — сам
    репетитор, а чужих в базе нет (§13 ТЗ). Читается урок уже после проверки
    роли в dispatch.
    """

    @cached_property
    def lesson(self):
        lesson = services.get_any_lesson(self.kwargs["pk"])
        if lesson is None:
            raise Http404
        return lesson

    def get_success_url(self):
        return reverse("tutor_lesson", args=[self.lesson.pk])


class TutorLessonView(TutorLessonMixin, FormView):
    """Карточка урока: с кем, где, что задано и мои заметки. §16 ТЗ.

    Форма здесь одна — заметки после урока. Остальное на странице это кнопки
    со своими адресами: перенести, отменить, отметить проведённым. Каждая
    меняет расписание, поэтому каждая уходит отдельным POST, а не ссылкой.
    """

    form_class = TutorLessonNotesForm
    template_name = "cabinet/tutor/lesson.html"

    def get_initial(self):
        return {"tutor_notes": self.lesson.tutor_notes}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["lesson"] = self.lesson
        context["location"] = services.lesson_location(self.lesson)
        context["homeworks"] = self.lesson.homeworks.all()
        context["student_notes"] = services.student_notes(self.lesson.student)
        context["started"] = self.lesson.starts_at_utc <= timezone.now()
        # Запрос ученика по этому уроку, если он ждёт решения: решать его
        # здесь незачем — для этого есть «Сегодня», — но знать о нём надо,
        # иначе репетитор двинет урок, которого ученик уже просил не трогать.
        context["request_pending"] = services.pending_request(self.lesson)
        return context

    def form_valid(self, form):
        services.save_lesson_notes(self.lesson, form.cleaned_data["tutor_notes"])
        messages.success(self.request, _("Заметки сохранены."))
        return super().form_valid(form)


class TutorLessonDoneView(TutorLessonMixin, View):
    """Отметка «урок проведён». Только POST: меняет счётчик и зовёт отзыв."""

    def post(self, request, pk):
        try:
            services.mark_lesson_done(self.lesson)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, _("Урок отмечен проведённым."))
        # С «Сегодня» отмечают по нескольку уроков подряд: туда и возвращаем.
        if request.POST.get("back") == "today":
            return redirect("tutor_home")
        return redirect(self.get_success_url())


class TutorLessonUndoDoneView(TutorLessonMixin, View):
    """Снять ошибочную отметку «проведён». Только POST: меняет счёт занятий."""

    def post(self, request, pk):
        try:
            services.undo_lesson_done(self.lesson)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, _("Отметка снята, урок больше не считается."))
        return redirect(self.get_success_url())


class TutorLessonMoveView(TutorLessonMixin, FormView):
    """Перенос урока решением репетитора. §16 ТЗ.

    Свободные слоты здесь не показываем нарочно: они нарезаны по правилам для
    ученика — только внутри окон и не раньше чем через сутки (§5 ТЗ).
    Репетитор этими правилами не связан и ставит время сам, а занятость
    проверяет services в момент переноса.
    """

    form_class = TutorLessonMoveForm
    template_name = "cabinet/tutor/lesson_move.html"

    def get_initial(self):
        # Поле показывает нынешнее время урока в поясе репетитора: его
        # включает UserTimezoneMiddleware, а браузеру нужно наивное значение.
        return {"starts_at": timezone.localtime(self.lesson.starts_at_utc)}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["lesson"] = self.lesson
        return context

    def form_valid(self, form):
        try:
            moved = services.move_lesson_by_tutor(
                self.lesson, form.cleaned_data["starts_at"]
            )
        except ValidationError as error:
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        messages.success(self.request, _("Урок перенесён, ученику ушло уведомление."))
        # Ведём на новый урок, а не на старый: перенос — это новая строка в
        # базе, а у старой теперь статус «перенесён» и больше ничего (§5 ТЗ).
        return redirect("tutor_lesson", pk=moved.pk)


class TutorLessonCancelView(TutorLessonMixin, FormView):
    """Отмена урока репетитором: сначала переспрашиваем, потом отменяем.

    Шаг подтверждения такой же, как у отмены учеником и у массовой отмены в
    админке: отмена применяется сразу и сразу уходит ученику, случайным
    нажатием такое делать нельзя.
    """

    form_class = TutorCancelForm
    template_name = "cabinet/tutor/lesson_cancel.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["lesson"] = self.lesson
        return context

    def form_valid(self, form):
        if "confirm" not in self.request.POST:
            return self.form_invalid(form)
        try:
            services.cancel_lesson(
                self.lesson, by=Role.TUTOR, reason=form.cleaned_data["comment"]
            )
        except ValidationError as error:
            # Пока спрашивали подтверждение, урок отменили или провели.
            messages.error(self.request, " ".join(error.messages))
        else:
            messages.success(
                self.request, _("Урок отменён, ученику ушло уведомление.")
            )
        return super().form_valid(form)


class TutorLessonCreateView(TutorOnlyMixin, FormView):
    """Новый урок: сюда ведёт клик по пустому месту в календаре. §16 ТЗ.

    Время и ученик подставляются из адреса — то самое место, по которому
    кликнули. Всё остальное репетитор дозаполняет руками.
    """

    form_class = TutorLessonForm
    template_name = "cabinet/tutor/lesson_form.html"

    def get_initial(self):
        initial = {}
        try:
            initial["starts_at"] = datetime.strptime(
                self.request.GET.get("at", ""), DATETIME_LOCAL
            )
        except ValueError:
            pass  # адрес без времени или с мусором — поле просто пустое
        # Ученик в адресе — подсказка из его карточки, а не право на что-то:
        # выбрать всё равно можно только из списка активных.
        try:
            student = services.any_student(int(self.request.GET.get("student", "")))
        except (TypeError, ValueError):
            student = None
        if student is not None:
            initial["student"] = student
        return initial

    def form_valid(self, form):
        try:
            lesson = services.create_lesson(
                student=form.cleaned_data["student"],
                starts_at_utc=form.cleaned_data["starts_at"],
                duration_minutes=form.cleaned_data["duration_minutes"],
                mode=form.cleaned_data["mode"],
                location=form.cleaned_data["location"],
            )
        except ValidationError as error:
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        messages.success(self.request, _("Урок поставлен."))
        return redirect("tutor_lesson", pk=lesson.pk)


# --- Абонементы. §17 ТЗ --------------------------------------------------------


class TutorSubscriptionView(TutorOnlyMixin, FormView):
    """Вписать оплату ученика или исправить уже вписанную.

    Адресов два, а страница одна: у новой оплаты в адресе ученик, у
    существующей — номер абонемента, и ученик берётся из него.
    """

    form_class = TutorSubscriptionForm
    template_name = "cabinet/tutor/subscription_form.html"

    @cached_property
    def subscription(self):
        if "student_pk" in self.kwargs:
            return None
        subscription = services.get_subscription(self.kwargs["pk"])
        if subscription is None:
            raise Http404
        return subscription

    @cached_property
    def student(self):
        if self.subscription is not None:
            return self.subscription.student
        student = services.any_student(self.kwargs["student_pk"])
        if student is None:
            raise Http404
        return student

    def get_initial(self):
        if self.subscription is None:
            return {"starts_on": services.subscription_start_hint(self.student)}
        return {
            "lessons": self.subscription.lessons,
            "starts_on": self.subscription.starts_on,
            "next_payment_on": self.subscription.next_payment_on,
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["student"] = self.student
        context["subscription"] = self.subscription
        return context

    def form_valid(self, form):
        try:
            services.save_subscription(
                self.student, subscription=self.subscription, **form.cleaned_data
            )
        except ValidationError as error:
            form.add_error(None, error.messages)
            return self.form_invalid(form)
        messages.success(self.request, _("Абонемент сохранён."))
        return redirect("tutor_student", pk=self.student.pk)


class TutorSubscriptionDeleteView(TutorOnlyMixin, View):
    """Убрать ошибочную оплату. Только POST."""

    def post(self, request, pk):
        subscription = services.get_subscription(pk)
        if subscription is None:
            raise Http404
        services.delete_subscription(subscription)
        messages.success(request, _("Абонемент удалён."))
        return redirect("tutor_student", pk=subscription.student_id)


# --- Серии занятий. §16 ТЗ ----------------------------------------------------

# Что стало с уроками после правки серии — по тому же приёму, что и разница
# в слотах ниже: моменты по UTC переживают редирект в сессии, а язык и пояс
# решаются при отрисовке.
SERIES_CHANGE_SESSION = "series_change"
SERIES_CHANGE_SHOWN = 12


def _remember_series_change(request, change):
    """Запомнить, что стало с уроками, до редиректа в карточку ученика."""
    if not change:
        request.session.pop(SERIES_CHANGE_SESSION, None)
        return
    request.session[SERIES_CHANGE_SESSION] = {
        "appeared": [moment.isoformat() for moment in change.appeared[:SERIES_CHANGE_SHOWN]],
        "moved": [
            [was.isoformat(), now.isoformat()]
            for was, now in change.moved[:SERIES_CHANGE_SHOWN]
        ],
        "gone": [moment.isoformat() for moment in change.gone[:SERIES_CHANGE_SHOWN]],
        "appeared_total": len(change.appeared),
        "moved_total": len(change.moved),
        "gone_total": len(change.gone),
    }


def _pop_series_change(request):
    """Достать разницу по урокам и убрать её из сессии: показываем один раз."""
    saved = request.session.pop(SERIES_CHANGE_SESSION, None)
    if not saved:
        return None
    return {
        "appeared": [datetime.fromisoformat(value) for value in saved["appeared"]],
        "moved": [
            (datetime.fromisoformat(was), datetime.fromisoformat(now))
            for was, now in saved["moved"]
        ],
        "gone": [datetime.fromisoformat(value) for value in saved["gone"]],
        "appeared_total": saved["appeared_total"],
        "moved_total": saved["moved_total"],
        "gone_total": saved["gone_total"],
        "shown": SERIES_CHANGE_SHOWN,
    }


class TutorSeriesView(TutorOnlyMixin, FormView):
    """Серия занятий: новая и правка существующей. §16 ТЗ.

    Это главное действие при новом ученике, поэтому оно живёт здесь, а не в
    админке. Ученика в адресе новой серии передаёт его карточка — это
    подсказка, а не право: выбрать всё равно можно только из списка активных.

    День и время вводятся в поясе репетитора; в время ученика, каким серия
    лежит в базе, их переводит services (§15 ТЗ).
    """

    form_class = TutorSeriesForm
    template_name = "cabinet/tutor/series_form.html"
    # Время занято — спрашиваем, ставить ли всё равно.
    ask_overlap = False

    @cached_property
    def object(self):
        """Серия из адреса. Адрес без номера — значит, заводим новую."""
        if "pk" not in self.kwargs:
            return None
        series = services.get_series(self.kwargs["pk"])
        if series is None:
            raise Http404
        return series

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["series"] = self.object
        kwargs["ask_overlap"] = self.ask_overlap or "allow_overlap" in self.request.POST
        return kwargs

    def get_initial(self):
        today = services.tutor_local_date(timezone.now())
        if self.object is None:
            initial = {"start": today}
            # Ученик из адреса — пришли из его карточки, выбирать второй раз
            # незачем.
            try:
                student = services.any_student(int(self.request.GET.get("student", "")))
            except (TypeError, ValueError):
                student = None
            if student is not None:
                initial["student"] = student
            return initial

        # Правка: показываем серию такой, какой её видит репетитор.
        when = services.series_tutor_when(self.object)
        return {
            "weekday": when.weekday,
            "time_local": when.time_local,
            "duration_minutes": self.object.duration_minutes,
            "mode": self.object.mode,
            "start": today,
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["series"] = self.object
        context["student"] = self.object.student if self.object else None
        return context

    def form_valid(self, form):
        try:
            series, change, done = self._save(form.cleaned_data)
        except services.SeriesOverlap as error:
            self.ask_overlap = True
            if self.object is not None:
                # В базе всё откатилось, а в памяти серия уже новая.
                self.object.refresh_from_db()
            # Новая форма с галочкой, введённое в ней остаётся.
            form = self.get_form()
            form.is_valid()
            form.add_error(None, error.messages)
            return self.form_invalid(form)
        messages.success(self.request, done)
        _remember_series_change(self.request, change)
        return redirect("tutor_student", pk=series.student_id)

    def _save(self, data):
        """Завести или поправить серию: (серия, что с уроками, что сказать)."""
        allow_overlap = data.get("allow_overlap", False)
        if self.object is None:
            series, change = services.create_series(
                student=data["student"],
                weekday=data["weekday"],
                time_tutor=data["time_local"],
                duration_minutes=data["duration_minutes"],
                mode=data["mode"],
                active_from=data["start"],
                allow_overlap=allow_overlap,
            )
            return series, change, _("Серия заведена.")
        change = services.update_series(
            self.object,
            weekday=data["weekday"],
            time_tutor=data["time_local"],
            duration_minutes=data["duration_minutes"],
            mode=data["mode"],
            from_date=data["start"],
            allow_overlap=allow_overlap,
        )
        return self.object, change, _("Серия изменена.")


class TutorSeriesStopView(TutorOnlyMixin, View):
    """Остановить серию: ученик закончил заниматься. §16 ТЗ.

    Только POST: правка убирает из расписания будущие уроки. Что именно
    исчезло, карточка ученика показывает сразу же.
    """

    def post(self, request, pk):
        series = services.get_series(pk)
        if series is None:
            raise Http404
        change = services.stop_series(series)
        _remember_series_change(request, change)
        messages.success(request, _("Серия остановлена."))
        return redirect("tutor_student", pk=series.student_id)


# --- Расписание: окна недели и исключения. §16 ТЗ ------------------------------

# Разница в слотах переживает редирект в сессии: правка уходит POST'ом, а
# показать её надо на странице расписания, куда POST и возвращает. Кладём
# моменты по UTC, а не готовые строки: язык и пояс решаются при отрисовке.
SLOT_CHANGE_SESSION = "slot_change"
# Сколько изменившихся слотов показываем списком. Остальные — числом: снять
# окно на весь день значит убрать десятки слотов, и перечислять их незачем.
SLOT_CHANGE_SHOWN = 12


def _remember_slot_change(request, change):
    """Запомнить разницу в слотах до редиректа на страницу расписания."""
    if not change:
        request.session.pop(SLOT_CHANGE_SESSION, None)
        return
    request.session[SLOT_CHANGE_SESSION] = {
        "appeared": [slot.value for slot in change.appeared[:SLOT_CHANGE_SHOWN]],
        "disappeared": [slot.value for slot in change.disappeared[:SLOT_CHANGE_SHOWN]],
        "appeared_total": len(change.appeared),
        "disappeared_total": len(change.disappeared),
    }


def _pop_slot_change(request):
    """Достать разницу в слотах и убрать её из сессии: показываем один раз."""
    saved = request.session.pop(SLOT_CHANGE_SESSION, None)
    if not saved:
        return None
    return {
        # Момент по UTC — обратно в datetime: шаблон покажет его в поясе
        # репетитора сам, как и всё остальное время в кабинете.
        "appeared": [datetime.fromisoformat(value) for value in saved["appeared"]],
        "disappeared": [
            datetime.fromisoformat(value) for value in saved["disappeared"]
        ],
        "appeared_total": saved["appeared_total"],
        "disappeared_total": saved["disappeared_total"],
        "shown": SLOT_CHANGE_SHOWN,
    }


class TutorAvailabilityView(TutorOnlyMixin, TemplateView):
    """Мои окна недели и исключения, а рядом — что из них получилось. §16 ТЗ.

    Свободные слоты показываются той же функцией, которой они достаются
    ученику: предпросмотр, считающий по-своему, врал бы ровно в тех случаях,
    ради которых он и нужен (§2 ТЗ).
    """

    template_name = "cabinet/tutor/availability.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["week"] = services.week_template()
        context["exceptions"] = services.upcoming_exceptions()
        context["preview"] = services.free_slot_preview()
        # Разница после последней правки, если она только что была.
        context["change"] = _pop_slot_change(self.request)
        return context


class TutorScheduleEditMixin(TutorOnlyMixin):
    """Общее у правки окна и правки исключения.

    Обе меняют то, из чего нарезаются слоты, поэтому обе уходят в services
    через apply_schedule_change: он и делает правку, и считает, что от неё
    стало с чужим свободным временем.
    """

    template_name = "cabinet/tutor/schedule_form.html"
    success_url = reverse_lazy("tutor_availability")

    # Чем отличаются два экрана: заголовками и адресом кнопки «Убрать».
    heading_new = ""
    heading_edit = ""
    delete_url_name = ""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.object
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["object"] = self.object
        context["heading"] = self.heading_edit if self.object else self.heading_new
        if self.object is not None:
            context["delete_url"] = reverse(
                self.delete_url_name, args=[self.object.pk]
            )
        return context

    def form_valid(self, form):
        change = services.apply_schedule_change(form.save)
        _remember_slot_change(self.request, change)
        messages.success(self.request, _("Расписание сохранено."))
        return redirect(self.success_url)


class TutorWindowView(TutorScheduleEditMixin, FormView):
    """Окно недели: новое или правка существующего. §16 ТЗ."""

    form_class = TutorWindowForm
    heading_new = _("Новое окно")
    heading_edit = _("Окно недели")
    delete_url_name = "tutor_window_delete"

    @cached_property
    def object(self):
        """Окно из адреса. Адрес без номера — значит, заводим новое."""
        if "pk" not in self.kwargs:
            return None
        window = services.get_window(self.kwargs["pk"])
        if window is None:
            raise Http404
        return window

    def get_initial(self):
        # День недели приходит из строки «добавить» рядом с нужным днём:
        # выбирать его второй раз в списке не приходится.
        try:
            return {"weekday": Weekday(int(self.request.GET.get("weekday", "")))}
        except (TypeError, ValueError):
            return {}


class TutorExceptionView(TutorScheduleEditMixin, FormView):
    """Исключение на дату: не работаю или дополнительное окно. §16 ТЗ."""

    form_class = TutorExceptionForm
    heading_new = _("Новое исключение")
    heading_edit = _("Исключение на дату")
    delete_url_name = "tutor_exception_delete"

    @cached_property
    def object(self):
        if "pk" not in self.kwargs:
            return None
        exception = services.get_exception(self.kwargs["pk"])
        if exception is None:
            raise Http404
        return exception

    def get_initial(self):
        try:
            return {"date": date.fromisoformat(self.request.GET.get("date", ""))}
        except ValueError:
            return {}


class TutorScheduleDeleteView(TutorOnlyMixin, View):
    """Убрать окно или исключение. Только POST: правка меняет чужие слоты.

    Отдельной страницы «точно убрать?» здесь нет нарочно, в отличие от отмены
    урока. Отмена урока уходит ученику уведомлением и ломает его планы, а
    убранное окно ничего ни у кого не отменяет: уроки, которые в нём стоят,
    остаются на месте, а само окно заводится обратно в два поля. Что при этом
    стало со свободным временем, страница показывает сразу же.
    """

    # Чем занимаемся: как найти объект и как его убрать.
    find = None
    remove = None

    def post(self, request, pk):
        target = self.find(pk)
        if target is None:
            raise Http404

        change = services.apply_schedule_change(lambda: self.remove(target))
        _remember_slot_change(request, change)
        messages.success(request, _("Убрано."))
        return redirect("tutor_availability")


class TutorWindowDeleteView(TutorScheduleDeleteView):
    find = staticmethod(services.get_window)
    remove = staticmethod(services.delete_window)


class TutorExceptionDeleteView(TutorScheduleDeleteView):
    find = staticmethod(services.get_exception)
    remove = staticmethod(services.delete_exception)
