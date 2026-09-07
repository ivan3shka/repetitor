"""Переключение языка интерфейса вслед за настройкой пользователя."""

from django.conf import settings
from django.urls import translate_url
from django.utils import translation


def redirect_in_user_language(response, user):
    """Увести ответ-редирект на ту же страницу, но на языке пользователя.

    Хранилища языка в сессии в Django нет с версии 4.0, поэтому язык живёт
    в куке и в префиксе URL. Меняем оба, иначе человек уедет на /ru/, а кука
    останется испанской и следующий заход снова всё перевернёт.
    """
    language = user.language
    if not any(code == language for code, _name in settings.LANGUAGES):
        return response

    location = response.get("Location")
    if location:
        response["Location"] = translate_url(location, language)
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME,
        language,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        samesite=settings.LANGUAGE_COOKIE_SAMESITE,
    )
    translation.activate(language)
    return response
