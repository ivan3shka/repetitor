"""URL-конфиг только для тестов доступа.

Проверять правило «чужой объект — 404» надо на странице с чужим объектом
в адресе, а в кабинете такие страницы появятся только на шаге 4. Поэтому
здесь стоит крошечная вьюха на том же миксине, что будут использовать они.
Тест проверяет сам механизм, а не конкретную будущую страницу.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.urls import include, path
from django.views.generic.detail import BaseDetailView

from core.access import OwnObjectMixin
from core.models import Lesson


class ProbeLessonView(LoginRequiredMixin, OwnObjectMixin, BaseDetailView):
    model = Lesson

    def render_to_response(self, context):
        return HttpResponse(str(self.object.pk))


urlpatterns = [
    path("probe/lesson/<int:pk>/", ProbeLessonView.as_view(), name="probe_lesson"),
    path("", include("core.urls")),
]
