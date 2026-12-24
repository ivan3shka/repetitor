from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from core.views import health, robots, sitemap

# Вне языковых префиксов админка и проверка «сайт жив». Переключатель языка у нас свой,
# он живёт в core.urls: стандартный django.conf.urls.i18n умеет менять лишь
# куку и не знает про поле языка в профиле.
urlpatterns = [
    path("admin/", admin.site.urls),
    # Для внешнего наблюдателя: см. «Узнавать о поломках» в docs/server.md.
    path("health/", health, name="health"),
    path("robots.txt", robots, name="robots"),
    path("sitemap.xml", sitemap, name="sitemap"),
]

# Публичные страницы живут под /ru/ и /es/.
urlpatterns += i18n_patterns(
    path("", include("core.urls")),
)

# Статику здесь не заводим: её отдаёт whitenoise, мидлварь до маршрутов,
# одинаково при DEBUG=1 и на проде. Django сам раздаёт файлы только под
# runserver, которого у нас нигде нет, — на этом раньше и ломалась админка.
# Загруженные файлы — другое дело: они отдаются вьюхой с проверкой прав
# (§13 ТЗ), а эта строка нужна только для картинок в разработке.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
