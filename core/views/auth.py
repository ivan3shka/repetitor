"""Вход, выход и смена пароля."""

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.contrib import messages
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

from core import devices, services
from core.forms import (
    EmailAuthenticationForm,
    StyledPasswordChangeForm,
    StyledSetPasswordForm,
)
from core.views.language import apply_language


class LoginView(auth_views.LoginView):
    """Вход по email и паролю."""

    template_name = "auth/login.html"
    authentication_form = EmailAuthenticationForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        # Дальше сайт говорит с человеком на его языке, а не на языке той
        # страницы, с которой он пришёл входить.
        return apply_language(response, self.request.user.language)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Для ссылки «забыли пароль»: новый присылает бот.
        context["bot_username"] = settings.TELEGRAM_BOT_USERNAME
        return context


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


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Новый пароль по одноразовой ссылке из бота. §13 ТЗ.

    Проверку ссылки делает Django: подпись, срок и то, что пароль с тех пор не
    меняли. Он же сразу убирает код из адреса в сессию, чтобы ссылка не осталась
    в истории браузера.
    """

    template_name = "auth/password_reset_confirm.html"
    form_class = StyledSetPasswordForm
    success_url = reverse_lazy("login")

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        # Архивному вход закрыт, и новый пароль его не открывает.
        return None if user is None or user.is_archived else user

    def form_valid(self, form):
        response = super().form_valid(form)
        services.finish_password_reset(self.user)
        # Ссылка пришла в его чат, значит и браузер его. Так хозяин войдёт с
        # нового телефона, даже если логин сейчас заперт чужими попытками.
        devices.remember(self.request, response, self.user)
        messages.success(self.request, _("Пароль изменён. Войдите с новым."))
        return response
