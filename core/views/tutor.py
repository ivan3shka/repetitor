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
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView, View

from core import services
from core.access import TutorOnlyMixin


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


class TutorStudentsView(TutorSectionView):
    heading = _("Ученики")
    summary = _(
        "Список учеников и карточка каждого: профиль, серии занятий, уроки, "
        "домашки, лента и отзывы на одной странице."
    )
    admin_links = (
        (_("Ученики в админке"), reverse_lazy("admin:core_user_changelist")),
        (_("Серии занятий"), reverse_lazy("admin:core_lessonseries_changelist")),
    )


class TutorCalendarView(TutorSectionView):
    heading = _("Календарь")
    summary = _(
        "Все уроки сразу, а не по одному ученику: сетка месяца и неделя "
        "по часам вместе с окнами доступности."
    )
    admin_links = ((_("Уроки в админке"), reverse_lazy("admin:core_lesson_changelist")),)


class TutorChatsView(TutorSectionView):
    heading = _("Чаты")
    summary = _(
        "Ленты учеников: сверху те, где есть непрочитанное. Внутри — "
        "переписка, ответ и прикрепление файлов."
    )
    admin_links = (
        (_("Ленты в админке"), reverse_lazy("admin:core_thread_changelist")),
    )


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
