from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

# Вне языковых префиксов только админка. Переключатель языка у нас свой,
# он живёт в core.urls: стандартный django.conf.urls.i18n умеет менять лишь
# куку и не знает про поле языка в профиле.
urlpatterns = [
    path("admin/", admin.site.urls),
]

# Публичные страницы живут под /ru/ и /es/.
urlpatterns += i18n_patterns(
    path("", include("core.urls")),
)

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
