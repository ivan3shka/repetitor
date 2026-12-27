"""Хелперы шаблонов лендинга."""

import re

from django import template
from django.utils.translation import get_language

register = template.Library()


@register.filter
def loc(obj, field_name):
    """Взять поле на языке интерфейса: loc:"title" даст title_es или title_ru.

    Если перевода нет, показываем русский вариант — пустая дырка на странице
    хуже, чем строка на другом языке.
    """
    language = get_language() or "ru"
    value = getattr(obj, f"{field_name}_{language[:2]}", "")
    return value or getattr(obj, f"{field_name}_ru", "")


@register.simple_tag
def current_language():
    return get_language()


@register.filter
def tidy(text):
    """Поправить типографику: дефис между словами — это тире, «₽» не отрываем.

    В базе остаётся то, что ввёл человек, меняется только показ. Диапазоны
    вроде «2018–2023» и слова через дефис не трогаем: рядом с ними нет пробела.
    """
    text = re.sub(r"(?<=\S)[ \t]+-(?=\s|$)", "\u00a0—", str(text or "").strip())
    return re.sub(r"(?<=\d) (?=₽)", "\u00a0", text)


@register.filter
def text_blocks(text):
    """Разбить текст из админки на абзацы и списки.

    Обычное поле не умеет списков, поэтому их набирают дефисами. Подряд идущие
    строки с дефиса собираем в один список, остальные — абзацы.
    """
    blocks = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        item = re.match(r"[-–—•]\s+(.+)", line)
        if item is None:
            blocks.append({"text": tidy(line)})
        elif blocks and "points" in blocks[-1]:
            blocks[-1]["points"].append(tidy(item[1]))
        else:
            blocks.append({"points": [tidy(item[1])]})
    return blocks
