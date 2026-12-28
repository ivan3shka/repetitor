"""Модели проекта, разложенные по разделам ТЗ.

Импортировать как обычно: ``from core.models import Lesson``.
"""

from core.models.content import (
    CredentialItem,
    Direction,
    FaqItem,
    GalleryPhoto,
    SiteSettings,
)
from core.models.feedback import Attachment, BotDraft, Homework, Message, Thread
from core.models.leads import Lead
from core.models.notifications import Notification
from core.models.payments import Subscription
from core.models.reviews import Review
from core.models.schedule import (
    Availability,
    AvailabilityException,
    Lesson,
    LessonSeries,
    RescheduleRequest,
)
from core.models.throttle import ActionAttempt
from core.models.users import (
    LoginAttempt,
    StudentProfile,
    TelegramLinkCode,
    User,
)

__all__ = [
    "ActionAttempt",
    "Attachment",
    "Availability",
    "AvailabilityException",
    "BotDraft",
    "CredentialItem",
    "Direction",
    "FaqItem",
    "GalleryPhoto",
    "Homework",
    "Lead",
    "Lesson",
    "LessonSeries",
    "LoginAttempt",
    "Message",
    "Notification",
    "RescheduleRequest",
    "Review",
    "SiteSettings",
    "StudentProfile",
    "Subscription",
    "TelegramLinkCode",
    "Thread",
    "User",
]
