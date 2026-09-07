"""Кнопки внизу экрана: своё меню ученику, своё репетитору. §9 ТЗ.

Подписи переводятся, поэтому сравнивать пришедший текст с одной строкой
нельзя: у ученика на испанском кнопка называется иначе, а старая клавиатура
может остаться в чате и после смены языка. `matches` смотрит все языки сразу.
"""

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from django.conf import settings
from django.utils.translation import gettext, gettext_noop, override

# gettext_noop — строка только помечается для перевода, а переводится потом,
# когда уже известен язык читателя.

# Ученик
SCHEDULE = gettext_noop("Моё расписание")
HOMEWORK = gettext_noop("Домашка")
SEND = gettext_noop("Отправить работу или вопрос")
REVIEW = gettext_noop("Отзыв")
CABINET = gettext_noop("Открыть кабинет")

# Репетитор
UNREAD = gettext_noop("Непрочитанные")
TODAY = gettext_noop("Сегодня и завтра")
STUDENTS = gettext_noop("Ученики")

# Общая кнопка: выход из любого тупика, работает у всех и всегда.
MENU = gettext_noop("Меню")

STUDENT_ROWS = [[SCHEDULE, HOMEWORK], [SEND], [REVIEW, CABINET], [MENU]]
TUTOR_ROWS = [[UNREAD], [TODAY, STUDENTS], [MENU]]


def label(source):
    """Подпись кнопки на языке, который сейчас активен."""
    return gettext(source)


def _keyboard(rows):
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label(item)) for item in row] for row in rows],
        resize_keyboard=True,
    )


def student_menu():
    return _keyboard(STUDENT_ROWS)


def tutor_menu():
    return _keyboard(TUTOR_ROWS)


def for_user(user):
    """Клавиатура по роли. Строится под текущий язык."""
    return tutor_menu() if user.is_tutor else student_menu()


def matches(text, source):
    """Это нажатие на такую кнопку? Проверяем во всех языках сайта."""
    if not text:
        return False
    text = text.strip()
    for code, _name in settings.LANGUAGES:
        with override(code):
            if text == gettext(source):
                return True
    return False
