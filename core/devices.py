"""Знакомые устройства: на них чужие неудачные входы не действуют. §13 ТЗ.

Вход по логину запирается после десяти неудач с любых адресов, иначе пароль
подбирали бы с тысячи адресов сразу. Но так же просто и запереть хозяина:
достаточно знать его почту. Поэтому браузер, где в кабинет уже входили, получает
подписанную куку, и попытки с него считаются отдельно.

Кука не пускает в кабинет и пароль не заменяет: она только выбирает счётчик.
"""

from django.conf import settings
from django.core import signing
from django.utils.crypto import get_random_string

COOKIE = "known_device"
SALT = "core.devices"
MAX_AGE = 365 * 24 * 60 * 60
# На семейном компьютере входят и родитель, и ребёнок.
MAX_USERS = 5


def _read(request):
    """(номер устройства, кто с него входил). Поддельная кука — как никакой."""
    try:
        data = signing.loads(
            request.COOKIES.get(COOKIE, ""), salt=SALT, max_age=MAX_AGE
        )
        return str(data["id"]), [int(pk) for pk in data["users"]]
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return "", []


def login_key(request, email):
    """Ключ счётчика для этого логина. Пусто — устройство ему незнакомо."""
    # Внутри функции: services через модели зависит от готового реестра.
    from core import services

    device, users = _read(request)
    if not users:
        return ""
    user_id = services.user_id_by_login(email)
    return f"{user_id}:{device}" if user_id in users else ""


def remember(request, response, user):
    """Запомнить, что этот человек входил с этого браузера."""
    device, users = _read(request)
    if user.pk in users:
        return
    users = [user.pk, *users][:MAX_USERS]
    response.set_cookie(
        COOKIE,
        signing.dumps(
            {"id": device or get_random_string(16), "users": users}, salt=SALT
        ),
        max_age=MAX_AGE,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="Lax",
    )
