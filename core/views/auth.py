"""Вход, выход и смена пароля."""

from django.contrib.auth import views as auth_views
from django.contrib import messages
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

from core import services
from core.forms import EmailAuthenticationForm, StyledPasswordChangeForm
from core.views.language import apply_language


class LoginView(auth_views.LoginView):
    """Вход по email и паролю."""

    template_name = "auth/login.html"
    authentication_form = EmailAuthenticationForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        # Вошёл — значит это не перебор. Обнуляем неудачи по этому логину,
        # иначе ученик, вспомнивший пароль с пятой попытки, запирал бы сам
        # себя (§13 ТЗ). Только по своему логину: чужие попытки с того же
        # адреса — это чей-то перебор, и стирать их нельзя.
        services.reset_login_attempts(self.request.user.email)
        # Дальше сайт говорит с человеком на его языке, а не на языке той
        # страницы, с которой он пришёл входить.
        return apply_language(response, self.request.user.language)


class LogoutView(auth_views.LogoutView):
    """Выход. Только POST — по ссылке разлогинить чужой браузер нельзя."""

    next_page = reverse_lazy("index")


class PasswordChangeView(auth_views.PasswordChangeView):
    """Смена пароля. Сюда же принудительно уводит middleware после выдачи."""

    template_name = "auth/password_change.html"
    form_class = StyledPasswordChangeForm
    success_url = reverse_lazy("cabinet")

    def form_valid(self, form):
        response = super().form_valid(form)
        # Пароль теперь знает только ученик — требование снимаем.
        services.mark_password_changed(self.request.user)
        messages.success(self.request, _("Пароль изменён."))
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["forced"] = self.request.user.must_change_password
        return context
