"""Язык интерфейса: один переключатель на весь сайт.

Язык живёт в трёх местах сразу, и все три обязаны совпадать:

* префикс URL — /ru/ или /es/, по нему язык и определяется на каждой странице;
* кука — чтобы адреса без префикса (админка, корень) открывались правильно;
* поле в профиле — чтобы выбор пережил смену браузера, а бот знал, на каком
  языке писать.

Поэтому менять язык можно только здесь. Если развести это по разным местам,
они рано или поздно разъедутся, и человек увидит испанскую страницу с русской
кнопкой.
"""

from django.conf import settings
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect
from django.urls import translate_url
from django.utils.http import url_has_allowed_host_and_scheme

from core import services


def apply_language(response, language):
    """Довести выбранный язык до ответа: кука, префикс в Location, активация.

    Хранилища языка в сессии в Django нет с версии 4.0, поэтому кука и есть
    та самая «сессия», о которой обычно говорят.
    """
    if not services.is_supported_language(language):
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
    # translation.activate здесь звать не надо: язык на каждый запрос ставит
    # LocaleMiddleware по префиксу URL, а activate меняет состояние всего
    # потока и протекает за пределы этого ответа.
    return response


def set_language(request):
    """Переключатель языка из шапки.

    POST, а не ссылка: переключение меняет состояние — у авторизованного оно
    записывается в профиль. Заодно чужая страница не сможет подменить язык
    картинкой по адресу.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    language = request.POST.get("language", "")
    next_url = request.POST.get("next") or "/"
    # Возвращаемся только на свои страницы: иначе переключатель языка
    # превращается в готовый редирект на чужой сайт.
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = "/"

    if not services.is_supported_language(language):
        return redirect(next_url)

    if request.user.is_authenticated:
        # У авторизованного выбор языка — это настройка профиля, а не
        # состояние браузера: тот же язык увидит бот и письма.
        services.set_language(request.user, language)

    return apply_language(redirect(next_url), language)
