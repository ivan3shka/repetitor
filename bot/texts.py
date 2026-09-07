"""Тексты бота. Рисуют то, что достали из services, и ничего не решают.

Функции зовутся из bot/queries.py внутри синхронного кода: расписание и
домашка по дороге дочитывают связанные объекты из базы, а в асинхронном
хендлере это запрещено.

Время печатается через django.utils.timezone.localtime — пояс уже включён
мидлварью, отдельно ничего переводить не надо (§15 ТЗ).
"""

from django.utils.formats import date_format
from django.utils.timezone import localtime
from django.utils.translation import gettext, ngettext

from core import services

# «вторник, 9 сентября, 17:00» — привычный для человека порядок.
WHEN = "l, j E, H:i"
DAY = "j E"


def when(moment):
    """Момент времени словами, в поясе читателя."""
    return date_format(localtime(moment), WHEN)


def day(moment):
    return date_format(localtime(moment), DAY)


def schedule(lessons):
    """Ближайшие уроки списком."""
    if not lessons:
        return gettext(
            "Ближайших уроков пока нет. Как только появятся — они будут здесь."
        )

    lines = [gettext("Ближайшие уроки:"), ""]
    for lesson in lessons:
        lines.append(f"• {when(lesson.starts_at_utc)} — {lesson.get_mode_display()}")
        where = services.lesson_location(lesson)
        if where:
            lines.append(f"  {where}")
    return "\n".join(lines)


def homework(homeworks):
    """Что задано и до какого числа."""
    if not homeworks:
        return gettext("Пока ничего не задано.")

    lines = [gettext("Что задано:"), ""]
    for item in homeworks:
        lines.append(gettext("• до %(due)s") % {"due": when(item.due_at_utc)})
        if item.text:
            lines.append(f"  {item.text}")
        count = item.attachments.count()
        if count:
            lines.append(
                "  "
                + ngettext("%(count)d файл", "%(count)d файлов", count)
                % {"count": count}
            )
    return "\n".join(lines)


def files_added(count):
    """«Принял 3 файла» — часть подтверждения отправки."""
    return ngettext("%(count)d файл", "%(count)d файлов", count) % {"count": count}


def homework_label(item):
    """Как домашка называется в кнопке выбора."""
    return gettext("Домашка до %(due)s") % {"due": day(item.due_at_utc)}
