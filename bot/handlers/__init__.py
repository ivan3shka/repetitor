"""Хендлеры бота. Порядок роутеров важен — он и есть приоритет.

1. start    — /start в любом состоянии;
2. tutor    — реплаи репетитора;
3. student  — кнопки меню: они работают всегда и отменяют начатый шаг;
4. review   — шаги отзыва, пока он не дописан;
5. link     — всё от непривязанного чата: это попытка прислать код;
6. feedback — всё остальное от ученика уходит в ленту.

feedback стоит последним не случайно: он ловит любое сообщение, и всё, что
должно иметь свой смысл, обязано разобраться раньше.
"""

from bot.handlers.feedback import router as feedback_router
from bot.handlers.review import router as review_router
from bot.handlers.start import link_router, router as start_router
from bot.handlers.student import router as student_router
from bot.handlers.tutor import router as tutor_router

ROUTERS = [
    start_router,
    tutor_router,
    student_router,
    review_router,
    link_router,
    feedback_router,
]

__all__ = ["ROUTERS"]
