"""Правило доступа из §13 ТЗ: объект достаётся только через фильтр по владельцу.

Здесь одно место, где это правило записано. Вьюхи кабинета не пишут
``filter(student=request.user)`` руками — иначе рано или поздно кто-нибудь
забудет, и это самая частая дыра (§15 ТЗ).

Чужой объект отдаёт 404, а не 403: 403 сообщает, что объект существует,
а этого ученику знать не нужно.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404


def own_object_or_404(user, queryset, owner_field="student", **lookups):
    """Найти объект, принадлежащий user. Чужой или несуществующий — 404."""
    return get_object_or_404(queryset.filter(**{owner_field: user}), **lookups)


class OwnObjectMixin:
    """Для CBV: сужает выборку до объектов текущего пользователя.

    ``DetailView.get_object`` внутри зовёт ``get_queryset()``, поэтому чужой
    объект просто не находится и превращается в 404 сам собой.
    """

    owner_field = "student"

    def get_queryset(self):
        return super().get_queryset().filter(**{self.owner_field: self.request.user})


class TutorOnlyMixin(LoginRequiredMixin):
    """Раздел только для репетитора. §16 ТЗ.

    Гостя уводит на вход — этим занимается LoginRequiredMixin. Вошедшему
    ученику отдаёт 404, а не 403, по той же причине, что и чужой объект:
    о существовании кабинета репетитора ему знать незачем.

    Проверка стоит в dispatch, то есть до всякой работы вьюхи: ни один
    запрос данных не успеет случиться раньше проверки роли.
    """

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.is_tutor:
            raise Http404
        return super().dispatch(request, *args, **kwargs)
