"""Middleware проекта."""

import logging
from zoneinfo import ZoneInfoNotFoundError

from django.contrib.auth import logout
from django.shortcuts import redirect
from django.utils import timezone

from core import devices

logger = logging.getLogger(__name__)

# Куда можно ходить, пока пароль не сменён. Всё остальное уводит на смену.
# Имена без пространства имён: у админки url_name тоже "login"/"logout".
PASSWORD_CHANGE_EXEMPT = {
    "password_change",  # сама форма смены
    "password_reset_confirm",  # забыли выданный пароль — ссылка из бота
    "login",
    "logout",
    "set_language",  # переключатель языка, иначе не сменить язык формы
}


# Что браузеру разрешено загружать на наших страницах. Всё своё, с чужих
# адресов — ничего. Главное здесь script-src без 'unsafe-inline': даже если
# кто-то протащит <script> в текст сообщения, браузер его не выполнит. Поэтому
# скрипты живут только в файлах, а не внутри шаблонов.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        # Стили в атрибутах нужны календарю (место урока в процентах) и админке.
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)


class ContentSecurityPolicyMiddleware:
    """Запретить браузеру чужие и встроенные скрипты.

    В Django 5.2 своей настройки для этого нет, она появилась в 6.0.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        return response


class ArchivedUserMiddleware:
    """Отправили в архив — открытый кабинет закрывается на следующем запросе.

    Форма входа архивных не пускает, но у вошедшего раньше сессия живёт ещё
    две недели. Дальше запрос идёт как от гостя: кабинет сам уведёт на вход,
    а публичные страницы откроются.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and request.user.is_archived:
            logout(request)
        return self.get_response(request)


class KnownDeviceMiddleware:
    """Запомнить браузер, где вошли в кабинет: см. core/devices.py.

    Мидлварь, а не вьюха входа: дверей две, сайт и админка.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.user.is_authenticated:
            devices.remember(request, response, request.user)
        return response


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


class UserTimezoneMiddleware:
    """Показывать время в поясе пользователя. В базе оно всегда UTC (§5 ТЗ).

    Django рисует дату и время в «текущем» поясе, а он один на весь поток,
    поэтому переводить время во вьюхе бесполезно: шаблон всё равно покажет
    UTC. Достаточно один раз за запрос включить нужный пояс.

    Гостю пояс не включаем: у него его нет, а лендинг и так живёт без дат.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Пояс — состояние потока, а поток переиспользуется под следующий
        # запрос. Сбрасываем на входе, иначе чужой пояс протечёт к гостю.
        timezone.deactivate()
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            try:
                timezone.activate(user.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                # В базе оказался мусор. Показать UTC хуже, чем правильное
                # время, но лучше, чем пятисотка на каждой странице.
                logger.warning(
                    "У пользователя %s непонятный пояс %r", user.pk, user.timezone
                )
        return self.get_response(request)
