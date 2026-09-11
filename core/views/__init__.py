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
    RescheduleView,
    ReviewView,
    ScheduleView,
    attachment_download,
    detect_timezone,
    lesson_cancel,
    lesson_undo_cancel,
    past_lessons_page,
    telegram_connect,
)
from core.views.language import set_language
from core.views.landing import index, lead_create, privacy
from core.views.tutor import (
    TutorAvailabilityView,
    TutorCalendarView,
    TutorChatsView,
    TutorChatView,
    TutorHomeView,
    TutorHomeworkCreateView,
    TutorHomeworkQueueView,
    TutorHomeworkView,
    TutorResolveView,
    TutorStudentsView,
    TutorStudentView,
)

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
    "RescheduleView",
    "ReviewView",
    "ScheduleView",
    "TutorAvailabilityView",
    "TutorCalendarView",
    "TutorChatsView",
    "TutorChatView",
    "TutorHomeView",
    "TutorHomeworkCreateView",
    "TutorHomeworkQueueView",
    "TutorHomeworkView",
    "TutorResolveView",
    "TutorStudentsView",
    "TutorStudentView",
    "attachment_download",
    "detect_timezone",
    "index",
    "lead_create",
    "lesson_cancel",
    "lesson_undo_cancel",
    "past_lessons_page",
    "privacy",
    "set_language",
    "telegram_connect",
]
