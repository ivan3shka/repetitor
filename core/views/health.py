"""Жив ли сайт. Адрес для внешнего наблюдателя вроде UptimeRobot."""

from django.http import HttpResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from core import services


@never_cache
@require_safe
def health(request):
    """200 — сайт и база отвечают, очередь движется, место на диске есть.

    Иначе 503 или 500.

    Наружу не говорим ничего лишнего: страницу видит кто угодно.
    """
    if services.is_queue_stuck():
        return HttpResponse("queue", status=503, content_type="text/plain")
    if services.is_disk_low():
        return HttpResponse("disk", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")
