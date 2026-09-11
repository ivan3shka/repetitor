from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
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
    # Статику Django раздаёт сам только под runserver, а у нас везде gunicorn:
    # без этой строки всё из /static/ отвечает 404. Лендингу и кабинету это
    # незаметно — у них стили и скрипты приходят с CDN, — а вот админка без
    # своих файлов остаётся не только без оформления, но и без работающих
    # полей: select2 не загружается, и поле с автодополнением (ученик у серии
    # занятий и у урока) превращается в пустой список без единого варианта.
    # На проде статику отдаёт nginx (§2 ТЗ), собранная collectstatic.
    urlpatterns += staticfiles_urlpatterns()
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
