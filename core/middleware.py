"""Middleware проекта."""

from django.shortcuts import redirect

# Куда можно ходить, пока пароль не сменён. Всё остальное уводит на смену.
# Имена без пространства имён: у админки url_name тоже "login"/"logout".
PASSWORD_CHANGE_EXEMPT = {
    "password_change",  # сама форма смены
    "login",
    "logout",
    "set_language",  # переключатель языка, иначе не сменить язык формы
}


class PasswordChangeRequiredMiddleware:
    """Пока стоит must_change_password — пускаем только на смену пароля.

    Пароль ученику выдаёт репетитор, значит какое-то время его знают двое.
    Пока ученик не придумает свой, кабинет для него закрыт (§13 ТЗ).

    Проверяем в process_view, а не в __call__: к этому моменту URL уже разобран
    и видно имя маршрута. Сравнивать голые пути нельзя — их два на каждый
    маршрут, /ru/ и /es/.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated or not user.must_change_password:
            return None

        match = request.resolver_match
        if match is not None and match.url_name in PASSWORD_CHANGE_EXEMPT:
            return None

        return redirect("password_change")
