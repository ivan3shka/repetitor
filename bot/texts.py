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
from core.locale import DAY, day, when
from core.notifications import student_id_in, student_mark


def student_id_from(message):
    """Чью ленту продолжает этот реплай. None — пометки нет.

    Пометку «#42» ставит уведомление из очереди (core/notifications.py),
    читаем её здесь: репетитор отвечает на то сообщение реплаем.
    """
    if message is None:
        return None
    return student_id_in(message.text or message.caption or "")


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


# --- Что видит репетитор -----------------------------------------------------

# Сколько букв последнего сообщения показываем в списке непрочитанных.
PREVIEW = 200


def unread_card(item):
    """Одна лента, ждущая ответа. С пометкой «#42» — на неё и отвечают реплаем."""
    lines = [f"{item.student.full_name} · {student_mark(item.student)}"]
    lines.append(
        ngettext("%(count)d новое сообщение", "%(count)d новых сообщений", item.count)
        % {"count": item.count}
    )
    if item.last is not None:
        preview = (item.last.text or "").strip()[:PREVIEW]
        lines.append(preview if preview else gettext("(файл)"))
    lines += ["", gettext("Ответьте на это сообщение, чтобы написать ученику.")]
    return "\n".join(lines)


def no_unread():
    return gettext("Непрочитанных нет — всем ответили.")


def tutor_days(days):
    """Расписание репетитора на ближайшие дни, по дням."""
    blocks = []
    for number, day in enumerate(days):
        if number == 0:
            title = gettext("Сегодня")
        elif number == 1:
            title = gettext("Завтра")
        else:
            title = date_format(day.date, "l")
        lines = [f"{title}, {date_format(day.date, DAY)}:"]
        if not day.lessons:
            lines.append(gettext("  уроков нет"))
        for lesson in day.lessons:
            lines.append(
                f"  {date_format(localtime(lesson.starts_at_utc), 'H:i')} — "
                f"{lesson.student.full_name}"
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def students(rows):
    """Список учеников: имя и ближайший урок. rows: [(имя, урок или None)]."""
    if not rows:
        return gettext("Учеников пока нет.")

    lines = [gettext("Ученики:"), ""]
    for name, lesson in rows:
        if lesson is None:
            lines.append(gettext("• %(name)s — уроков не запланировано") % {"name": name})
        else:
            lines.append(f"• {name} — {when(lesson.starts_at_utc)}")
    return "\n".join(lines)
