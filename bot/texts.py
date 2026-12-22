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

from core import files, services
from core.choices import RequestStatus
from core.locale import DAY, day, when
from core.notifications import (
    homework_id_in,
    homework_line,
    student_id_in,
    with_reply_mark,
)


def _marked_text(message):
    return (message.text or message.caption or "") if message is not None else ""


def student_id_from(message):
    """Чью ленту продолжает этот реплай. None — пометки нет.

    Пометку «#42» ставит уведомление из очереди (core/notifications.py),
    читаем её здесь: репетитор отвечает на то сообщение реплаем.
    """
    return student_id_in(_marked_text(message))


def homework_id_from(message):
    """К какой домашке относится этот реплай. None — пометки нет.

    Пометку «#дз17» ставит то же уведомление, если ученик прислал работу
    по домашке. Ответ на него — это «домашка проверена», а не просто ответ
    в ленте: в §10 ТЗ это два разных события, и зависеть они должны от того,
    на что отвечают, а не от того, откуда репетитор отвечает.
    """
    return homework_id_in(_marked_text(message))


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


def files_over_limit(count):
    """Черновик уже полон: больше файлов в одно сообщение не влезет."""
    return ngettext(
        "%(count)d файл не взял: в одну отправку помещается %(limit)d.",
        "%(count)d файлов не взял: в одну отправку помещается %(limit)d.",
        count,
    ) % {"count": count, "limit": files.MAX_FILES}


def draft_collected(draft):
    """Что уже лежит в черновике. Человеку видно, что именно уйдёт."""
    parts = []
    if draft.files:
        parts.append(files_added(len(draft.files)))
    if draft.texts:
        parts.append(
            ngettext(
                "%(count)d сообщение текстом",
                "%(count)d сообщений текстом",
                len(draft.texts),
            )
            % {"count": len(draft.texts)}
        )
    if not parts:
        return ""
    return gettext("Накопилось: %(parts)s.") % {"parts": ", ".join(parts)}


def files_too_big(names):
    """Что не влезло по весу. Лимит тот же, что и на сайте (§13 ТЗ)."""
    return gettext(
        "Не взял, слишком тяжёлое (можно до %(limit)d МБ за раз): %(names)s"
    ) % {
        "limit": files.MAX_FILE_SIZE // 1024 // 1024,
        "names": ", ".join(names),
    }


def files_failed(names):
    """Что телеграм не отдал. Ошибка не наша, но молчать о ней нельзя."""
    return gettext(
        "Не получилось прочитать: %(names)s. Пришлите эти файлы ещё раз."
    ) % {"names": ", ".join(names)}


def homework_label(item):
    """Как домашка называется в кнопке выбора."""
    return gettext("Домашка до %(due)s") % {"due": day(item.due_at_utc)}


# --- Что видит репетитор -----------------------------------------------------

# Сколько букв последнего сообщения показываем в списке непрочитанных.
PREVIEW = 200


def unread_card(item):
    """Одна лента, ждущая ответа. С пометкой «#42» — на неё и отвечают реплаем."""
    homework = item.last.homework if item.last else None
    # Пометка — та же, что в уведомлении: ответить реплаем можно и сюда,
    # и туда, и событие ученику должно получиться одно и то же.
    lines = [with_reply_mark(item.student.full_name, item.student, homework)]
    homework_note = homework_line(homework)
    if homework_note:
        lines.append(homework_note)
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


# --- Переносы и отмены. §5 и §9 ТЗ ------------------------------------------


def moment_label(value):
    """Момент времени словами, в поясе читателя. Нужен подтверждению переноса."""
    return when(value)


def lesson_label(lesson):
    """Как урок называется в кнопке и в подтверждении."""
    return f"{when(lesson.starts_at_utc)} · {lesson.get_mode_display().lower()}"


def slot_label(slot):
    """Как свободный слот называется в кнопке. Время уже в поясе ученика."""
    return f"{date_format(slot.starts_at, DAY)}, {date_format(slot.starts_at, 'H:i')}"


def change_button(label):
    """Подпись кнопки под расписанием: с какого урока начинаем разговор."""
    return gettext("Изменить: %(lesson)s") % {"lesson": label}


def undo_button(label):
    """Отменённый урок ещё можно вернуть — покажем это прямо в расписании."""
    return gettext("Вернуть: %(lesson)s") % {"lesson": label}


def what_to_do(label):
    return gettext("Урок %(lesson)s. Что с ним сделать?") % {"lesson": label}


def no_slots():
    return gettext(
        "Свободного времени на ближайшие две недели нет. Напишите мне "
        "в ленту — договоримся."
    )


def pick_slot():
    return gettext("Выберите новое время. Показываю ближайшее свободное.")


def ask_comment():
    return gettext(
        "Хотите что-то добавить для репетитора? Напишите сообщением или "
        "нажмите «Без комментария»."
    )


def move_requested(wanted):
    return gettext(
        "Запрос отправлен: просим перенести на %(wanted)s. Репетитор "
        "подтвердит или предложит другое время."
    ) % {"wanted": wanted}


def confirm_cancel(label):
    return gettext("Точно отменить урок %(lesson)s?") % {"lesson": label}


def cancelled(label):
    return gettext(
        "Урок %(lesson)s отменён. Пока до него больше суток, отмену можно "
        "вернуть — кнопкой ниже."
    ) % {"lesson": label}


def uncancelled(label):
    return gettext("Урок %(lesson)s снова в расписании.") % {"lesson": label}


def lesson_not_found():
    return gettext("Не нашёл такого урока.")


def bad_button():
    """Кнопка прислала не то, что мы под неё клали."""
    return gettext("Не понял эту кнопку. Откройте меню и начните заново.")


# --- То же самое глазами репетитора ------------------------------------------


def reschedule_summary(reschedule):
    """Короткая строка о запросе: кто, когда, куда просит.

    Начинаем со своего слова, а не с имени: его пишет сам ученик (почему это
    важно — у REPLY_MARK в core/notifications.py).
    """
    student = reschedule.lesson.student
    if reschedule.requested_starts_at_utc is None:
        return gettext("Запрос · %(name)s: отмена урока %(when)s") % {
            "name": student.full_name,
            "when": when(reschedule.lesson.starts_at_utc),
        }
    return gettext("Запрос · %(name)s: %(when)s → %(wanted)s") % {
        "name": student.full_name,
        "when": when(reschedule.lesson.starts_at_utc),
        "wanted": when(reschedule.requested_starts_at_utc),
    }


def resolved(reschedule):
    """Что ответить репетитору после его решения."""
    if reschedule.status == RequestStatus.APPROVED:
        return gettext("Перенос подтверждён. Ученику сообщил.")
    return gettext("Запрос отклонён. Ученику сообщил.")


def ask_cancel_reason():
    """Причину отмены спрашиваем ровно так же, как комментарий к переносу."""
    return gettext(
        "Что случилось? Напишите пару слов — репетитор их увидит. "
        "Или нажмите «Без причины»."
    )


def ask_reject_comment():
    return gettext(
        "Почему не получается? Напишите пару слов — ученик их увидит. "
        "Или нажмите «Без комментария»."
    )


def already_resolved():
    return gettext("Этот запрос уже решён.")
