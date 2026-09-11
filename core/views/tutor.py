"""Кабинет репетитора. §16 ТЗ.

Вьюхи здесь только собирают данные из ``services`` и отдают их шаблону.
Своей логики у кабинета нет: те же функции читают сводка в боте и админка,
и расходиться этим ответам нельзя (§2 ТЗ).

Доступ один на весь раздел — TutorOnlyMixin. Проверка роли не размазана по
вьюхам: забыть её в одной из них было бы слишком легко (§13 ТЗ).
"""

from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView

from core import services
from core.access import TutorOnlyMixin


class TutorHomeView(TutorOnlyMixin, TemplateView):
    """«Сегодня»: уроки на сегодня и завтра, непрочитанное, несданное."""

    template_name = "cabinet/tutor/today.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Два дня: сегодня и завтра. День считается по поясу репетитора —
        # вечерний урок иначе уезжает во «вчера» (§15 ТЗ).
        days = services.tutor_schedule(days=2)
        context["today"] = days[0]
        context["tomorrow"] = days[1]
        context["unread"] = services.unread_threads()
        context["debts"] = services.overdue_homework()
        return context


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
