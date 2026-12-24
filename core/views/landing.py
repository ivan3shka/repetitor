"""Публичные страницы: лендинг, страницы направлений, заявка, политика."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse, translate_url
from django.utils.translation import get_language

from core import services
from core.exam_tasks import EXAM_TASKS, SOURCE_URL
from core.forms import LeadForm
from core.ip import client_ip
from core.models import CredentialItem, Direction, FaqItem, Review, SiteSettings
from core.templatetags.landing import loc


def _landing_context(request, direction=None):
    """Всё, из чего собирается лендинг. Контент целиком из базы.

    Главная и страница направления состоят из одних и тех же секций. У
    направления свои заголовок, цена и вопросы, остальное общее.
    """
    site = SiteSettings.load()
    context = {
        "settings": site,
        "page": direction,
        "hero_title": loc(site, "hero_title"),
        "hero_subtitle": loc(site, "hero_subtitle"),
        "price": {
            "hour": site.price_hour_usd,
            "currency": "USD",
            "note": loc(site, "price_note"),
        },
        # Есть свои цены — на главной вместо одной цифры ссылки на страницы:
        # цена в рублях и цена в долларах рядом только путают.
        "has_own_prices": direction is None
        and Direction.objects.exclude(slug=None).exclude(price_hour=None).exists(),
        "credentials": CredentialItem.objects.all(),
        "directions": Direction.objects.all(),
        "faq_items": FaqItem.objects.filter(direction=None),
        # Отзывы показываем все опубликованные, независимо от языка текста.
        "reviews": Review.objects.filter(is_published=True).select_related("student"),
        "form": LeadForm(initial={"direction": direction}),
        "canonical": request.build_absolute_uri(request.path),
        "alternates": [
            (code, request.build_absolute_uri(translate_url(request.path, code)))
            for code, _name in settings.LANGUAGES
        ],
    }
    if direction is not None:
        context["hero_title"] = loc(direction, "page_title") or loc(direction, "title")
        context["hero_subtitle"] = loc(direction, "page_subtitle") or loc(direction, "text")
        if direction.price_hour is not None:
            context["price"] = {
                "hour": direction.price_hour,
                "currency": direction.get_price_currency_display(),
                "note": loc(direction, "price_note"),
            }
        if direction.slug == "oge":
            context.update(exam_tasks=EXAM_TASKS, exam_source=SOURCE_URL)
        # Сначала вопросы про само направление, потом общие.
        context["faq_items"] = FaqItem.objects.filter(
            Q(direction=direction) | Q(direction=None)
        ).order_by(F("direction").asc(nulls_last=True), "order", "id")
    return context


def index(request):
    return render(request, "landing/index.html", _landing_context(request))


def direction_page(request, slug):
    direction = get_object_or_404(Direction, slug=slug)
    return render(request, "landing/index.html", _landing_context(request, direction))


def robots(request):
    """Поисковикам: кабинет и вход не нужны, список страниц — в sitemap.xml."""
    return render(
        request,
        "robots.txt",
        {"sitemap": request.build_absolute_uri(reverse("sitemap"))},
        content_type="text/plain",
    )


def sitemap(request):
    paths = [reverse("index"), reverse("privacy")]
    paths += [
        reverse("direction", args=[slug])
        for slug in Direction.objects.exclude(slug=None).values_list("slug", flat=True)
    ]
    urls = [
        request.build_absolute_uri(translate_url(path, code))
        for path in paths
        for code, _name in settings.LANGUAGES
    ]
    return render(request, "sitemap.xml", {"urls": urls}, content_type="application/xml")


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
