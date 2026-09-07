"""Фильтры: кому какой хендлер достаётся.

`user` в аргументах — это то, что положила UserMiddleware. Aiogram сам
передаёт фильтру только те ключи из данных, которые тот просит.
"""

from aiogram.filters import Filter

from bot import menu
from core.choices import Role


class Linked(Filter):
    """Чат привязан к аккаунту."""

    async def __call__(self, event, user=None):
        return user is not None


class NotLinked(Filter):
    """Чат ещё не привязан: всё, что он пишет, — попытка прислать код."""

    async def __call__(self, event, user=None):
        return user is None


class HasRole(Filter):
    """Роль привязанного пользователя: ученик или репетитор."""

    def __init__(self, role):
        self.role = role

    async def __call__(self, event, user=None):
        return user is not None and user.role == self.role


class MenuButton(Filter):
    """Нажата кнопка меню — на любом из языков сайта."""

    def __init__(self, source):
        self.source = source

    async def __call__(self, message, user=None):
        return menu.matches(message.text, self.source)


IsStudent = HasRole(Role.STUDENT)
IsTutor = HasRole(Role.TUTOR)
