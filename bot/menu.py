"""Главное меню ученика: кнопки внизу экрана. §9 ТЗ.

Подписи переводятся, поэтому сравнивать пришедший текст с одной строкой
нельзя: у ученика на испанском кнопка называется иначе, а старая клавиатура
может остаться в чате и после смены языка. `matches` смотрит все языки сразу.
"""

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from django.conf import settings
from django.utils.translation import gettext, gettext_noop, override

# gettext_noop — строка только помечается для перевода, а переводится потом,
# когда уже известен язык читателя.
SCHEDULE = gettext_noop("Моё расписание")
HOMEWORK = gettext_noop("Домашка")
SEND = gettext_noop("Отправить работу или вопрос")
REVIEW = gettext_noop("Отзыв")
CABINET = gettext_noop("Открыть кабинет")

ROWS = [[SCHEDULE, HOMEWORK], [SEND], [REVIEW, CABINET]]


def label(source):
    """Подпись кнопки на языке, который сейчас активен."""
    return gettext(source)


def main_menu():
    """Клавиатура главного меню. Строится под текущий язык."""
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label(item)) for item in row] for row in ROWS],
        resize_keyboard=True,
    )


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
