"""Вьюхи, разложенные по частям сайта.

Импортировать как обычно: ``from core import views`` и ``views.index``.
"""

from core.views.auth import LoginView, LogoutView, PasswordChangeView
from core.views.cabinet import (
    CabinetHomeView,
    FeedbackView,
    HomeworkListView,
    HomeworkView,
    LessonView,
    ProfileView,
    ScheduleView,
    attachment_download,
    detect_timezone,
    telegram_connect,
)
from core.views.language import set_language
from core.views.landing import index, lead_create, privacy

__all__ = [
    "CabinetHomeView",
    "FeedbackView",
    "HomeworkListView",
    "HomeworkView",
    "LessonView",
    "LoginView",
    "LogoutView",
    "PasswordChangeView",
    "ProfileView",
    "ScheduleView",
    "attachment_download",
    "detect_timezone",
    "index",
    "lead_create",
    "privacy",
    "set_language",
    "telegram_connect",
]
