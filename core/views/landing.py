"""Публичные страницы: лендинг, приём заявки, политика конфиденциальности."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.shortcuts import render
from django.utils.translation import get_language

from core import services
from core.forms import LeadForm
from core.ip import client_ip
from core.models import CredentialItem, Direction, FaqItem, Review, SiteSettings


def _landing_context(form=None):
    """Всё, из чего собирается лендинг. Контент целиком из базы."""
    return {
        "settings": SiteSettings.load(),
        "credentials": CredentialItem.objects.all(),
        "directions": Direction.objects.all(),
        "faq_items": FaqItem.objects.all(),
        # Отзывы показываем все опубликованные, независимо от языка текста.
        "reviews": Review.objects.filter(is_published=True).select_related("student"),
        "form": form if form is not None else LeadForm(),
    }


def index(request):
    return render(request, "landing/index.html", _landing_context())


def lead_create(request):
    """Приём заявки. Отвечает куском страницы — HTMX подставит его на место формы."""
    if request.method != "POST":
        return render(
            request,
            "landing/partials/lead_form.html",
            {"form": LeadForm(), "settings": SiteSettings.load()},
        )

    form = LeadForm(request.POST)
    if form.is_valid():
        try:
            # Язык берём из интерфейса, а не из формы: так видно, на каком
            # языке человек к нам пришёл, и на нём же потом отвечаем.
            services.create_lead(
                ip=client_ip(request), language=get_language(), **form.cleaned_data
            )
        except ValidationError as error:
            # Закрытый набор и слишком частая отправка. Оба текста готовит
            # services — показываем их над формой.
            form.add_error(None, error.messages)
        else:
            return render(request, "landing/partials/lead_thanks.html")

    return render(
        request,
        "landing/partials/lead_form.html",
        {"form": form, "settings": SiteSettings.load()},
    )


def privacy(request):
    servers = settings.PRIVACY_SERVER
    details = {
        "address": settings.PRIVACY_ADDRESS,
        "server": servers.get(get_language(), ""),
        "is_ready": bool(settings.PRIVACY_ADDRESS and all(servers.values())),
    }
    return render(
        request,
        "landing/privacy.html",
        {"settings": SiteSettings.load(), "privacy": details},
    )
