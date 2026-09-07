"""Хелперы шаблонов лендинга."""

from django import template
from django.urls import translate_url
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


@register.simple_tag(takes_context=True)
def switch_language_url(context, language_code):
    """Тот же адрес, но на другом языке."""
    request = context["request"]
    return translate_url(request.get_full_path(), language_code)


@register.simple_tag
def current_language():
    return get_language()
