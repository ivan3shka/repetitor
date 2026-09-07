"""Кабинет ученика. Всё под логином, каждый объект — только свой (§13 ТЗ)."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseNotAllowed
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView, UpdateView

from core import services
from core.forms import ProfileForm
from core.views.language import redirect_in_user_language


class CabinetHomeView(LoginRequiredMixin, TemplateView):
    """Главная кабинета. Пока только имя и меню — наполнится на шаге 4."""

    template_name = "cabinet/home.html"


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
        return redirect_in_user_language(response, self.object)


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
