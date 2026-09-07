"""Кабинет ученика. Всё под логином, каждый объект — только свой (§13 ТЗ)."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseNotAllowed
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView, TemplateView, UpdateView

from core import services
from core.access import OwnObjectMixin
from core.forms import ProfileForm
from core.models import Lesson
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
