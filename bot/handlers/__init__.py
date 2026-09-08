"""Хендлеры бота. Порядок роутеров важен — он и есть приоритет.

1. start    — /start в любом состоянии;
2. tutor    — реплаи репетитора;
3. student  — кнопки меню: они работают всегда и отменяют начатый шаг;
4. reschedule — переносы и отмены: кнопки под расписанием и под уведомлением;
5. review   — шаги отзыва, пока он не дописан;
6. link     — всё от непривязанного чата: это попытка прислать код;
7. feedback — работа и вопрос от ученика уходят в ленту;
8. fallback — всё, что не разобрали: бот переспрашивает, а не молчит.

Порядок и есть приоритет: чем важнее смысл сообщения, тем раньше роутер.
fallback стоит последним и ловит остаток.
"""

from bot.handlers.fallback import router as fallback_router
from bot.handlers.feedback import router as feedback_router
from bot.handlers.reschedule import router as reschedule_router
from bot.handlers.review import router as review_router
from bot.handlers.start import link_router, router as start_router
from bot.handlers.student import router as student_router
from bot.handlers.tutor import router as tutor_router

ROUTERS = [
    start_router,
    tutor_router,
    student_router,
    reschedule_router,
    review_router,
    link_router,
    feedback_router,
    fallback_router,
]

__all__ = ["ROUTERS"]
