"""Тексты уведомлений. Раздел 10 ТЗ.

Здесь только слова: что положить в очередь и кому — решает core/services.py.
Никаких запросов к базе за соседними объектами: всё, что нужно тексту,
приходит аргументами. Это не педантизм, а защита от круга импортов — services
зовёт этот модуль, а не наоборот.

Каждая функция первым аргументом получает читателя и внутри включает его язык
и пояс: текст готовится заранее, задолго до отправки, и никакой мидлвари,
которая сделала бы это за нас, рядом нет.
"""

import re

from django.utils.translation import gettext

from core.choices import RequestKind, RequestStatus
from core.locale import day, user_context, when
from core.templatetags.landing import loc

# Пометка в сообщении репетитору: «#42 · …», а для работы по домашке —
# «#42 #дз17 · …». По ней реплай в боте находит, чью ленту продолжать и к какой
# домашке относится ответ. Ставим и читаем в одном месте, чтобы формат не
# разъехался.
#
# Пометка всегда стоит в самом начале, и читаем мы её только там. Дальше идёт
# текст, который пишут сами ученики: имя, вопрос, комментарий. Ищи мы пометку
# по всему сообщению — ученик с именем «Вася #3» увёл бы ответ ученику №3.
# Отсюда правило: сообщение репетитору не может начинаться с чужого текста.
# Впереди — либо пометка, либо наши собственные слова.
#
# Пометки не переводятся нарочно. Переведи их — и регулярка перестанет
# находить своё же: сообщение писалось на языке репетитора, а разбирается
# потом, когда активен уже неизвестно какой.
REPLY_MARK = re.compile(r"#(\d+)(?: #дз(\d+))? · ")

# Сколько букв сообщения показываем в уведомлении. Дальше — в ленте.
PREVIEW = 200


def with_reply_mark(text, student, homework=None):
    """Поставить перед текстом пометку «#42 · » — на такое отвечают реплаем.

    С домашкой получается «#42 #дз17 · »: ответ реплаем попадёт в неё же.
    """
    mark = f"#{student.pk}"
    if homework is not None:
        mark += f" #дз{homework.pk}"
    return f"{mark} · {text}"


def student_id_in(text):
    """Чью ленту продолжает этот текст. None — пометки в начале нет."""
    # match, а не search: он смотрит только в начало строки.
    found = REPLY_MARK.match(text or "")
    return int(found.group(1)) if found else None


def homework_id_in(text):
    """К какой домашке относится этот текст. None — пометки в начале нет."""
    found = REPLY_MARK.match(text or "")
    return int(found.group(2)) if found and found.group(2) else None


def homework_line(homework):
    """Строка «к какой домашке» — для человека. Пусто — домашки нет.

    Одна на уведомление репетитору и на карточку непрочитанного. Бот её не
    читает: номер домашки для ответа стоит в пометке, в начале сообщения.
    """
    if homework is None:
        return ""
    return gettext("Домашка до %(due)s") % {"due": day(homework.due_at_utc)}


def _files(count):
    return gettext("Вложений: %(count)d") % {"count": count}


def _preview(text):
    return (text or "").strip()[:PREVIEW]


# --- Ученику -----------------------------------------------------------------


def lesson_tomorrow(reader, lesson):
    """Напоминание за сутки. Ссылку не даём: она нужна перед уроком, не за день."""
    with user_context(reader):
        return gettext("Напоминаю про урок: %(when)s, %(mode)s.") % {
            "when": when(lesson.starts_at_utc),
            "mode": lesson.get_mode_display().lower(),
        }


def lesson_soon(reader, lesson, location):
    """Напоминание за час — со ссылкой или адресом (§10 ТЗ)."""
    with user_context(reader):
        lines = [
            gettext("Урок через час: %(when)s, %(mode)s.")
            % {
                "when": when(lesson.starts_at_utc),
                "mode": lesson.get_mode_display().lower(),
            }
        ]
        if location:
            lines.append(location)
        return "\n".join(lines)


def homework_due(reader, homework):
    with user_context(reader):
        lines = [
            gettext("Домашка ещё не сдана, срок — %(when)s.")
            % {"when": when(homework.due_at_utc)}
        ]
        if homework.text:
            lines.append(_preview(homework.text))
        return "\n".join(lines)


def homework_checked(reader, message, files=0):
    with user_context(reader):
        lines = [gettext("Репетитор посмотрел домашку.")]
        if message.text:
            lines += ["", _preview(message.text)]
        if files:
            lines.append(_files(files))
        return "\n".join(lines)


def thread_reply(reader, message, files=0):
    with user_context(reader):
        lines = [gettext("Ответ репетитора:")]
        if message.text:
            lines += ["", _preview(message.text)]
        if files:
            lines.append(_files(files))
        return "\n".join(lines)


def lesson_cancelled(reader, lesson, reason=""):
    with user_context(reader):
        lines = [
            gettext("Урок %(when)s отменён.") % {"when": when(lesson.starts_at_utc)}
        ]
        if reason:
            lines.append(reason)
        return "\n".join(lines)


def lesson_moved(reader, lesson, starts_at_utc):
    """Репетитор сам перенёс урок. Зовётся из календаря кабинета (§16 ТЗ).

    Молча двигать чужое время нельзя: у ученика на старый час могли быть
    свои планы. Событие своё, а не «решение по переносу»: там решение по
    просьбе ученика, здесь — новость, которой он не ждал.
    """
    with user_context(reader):
        return gettext("Урок %(was)s перенесён на %(now)s.") % {
            "was": when(lesson.starts_at_utc),
            "now": when(starts_at_utc),
        }


def schedule_changed(reader, appeared=0, moved=0, gone=0):
    """Репетитор поменял серию занятий, и расписание ученика поехало.

    Одно сообщение на всю правку, а не письмо на каждый урок: смена дня у
    серии трогает сразу все будущие занятия, и десять одинаковых уведомлений
    подряд — это не забота, а спам. Подробности человек посмотрит в кабинете,
    ссылка на расписание идёт вместе с текстом.

    Считаем занятия числами, а не перечисляем: список из десяти дат в
    уведомлении всё равно не читают.
    """
    with user_context(reader):
        lines = [gettext("Расписание изменилось — посмотрите в кабинете.")]
        counts = []
        if gone:
            counts.append(gettext("Убрано занятий: %(count)d.") % {"count": gone})
        if moved:
            counts.append(gettext("Перенесено: %(count)d.") % {"count": moved})
        if appeared:
            counts.append(gettext("Добавлено: %(count)d.") % {"count": appeared})
        if counts:
            lines.append(" ".join(counts))
        return "\n".join(lines)


def reschedule_resolved(reader, request):
    """Перенос подтверждён или отклонён. Зовётся из переносов (§5 ТЗ)."""
    with user_context(reader):
        approved = request.status == RequestStatus.APPROVED
        if request.kind == RequestKind.CANCEL:
            head = (
                gettext("Отмена урока %(when)s подтверждена.")
                if approved
                else gettext("Отменить урок %(when)s не получилось.")
            ) % {"when": when(request.lesson.starts_at_utc)}
        elif approved:
            head = gettext("Перенос подтверждён: урок теперь %(when)s.") % {
                "when": when(request.requested_starts_at_utc)
            }
        else:
            head = gettext("Перенос не подтверждён, урок остаётся %(when)s.") % {
                "when": when(request.lesson.starts_at_utc)
            }
        lines = [head]
        if request.tutor_comment:
            lines += ["", request.tutor_comment]
        return "\n".join(lines)


def review_invite(reader):
    with user_context(reader):
        return gettext(
            "Занятий уже набралось прилично. Если найдётся минута — оставьте отзыв, "
            "это правда помогает."
        )


# --- Репетитору ---------------------------------------------------------------


def new_lead(reader, lead, promised=None):
    """promised — цена по акции: её человеку обещал сайт, и её надо сдержать."""
    with user_context(reader):
        lines = [
            gettext("Заявка с сайта: %(name)s") % {"name": lead.name},
            f"{lead.get_contact_type_display()}: {lead.contact}",
        ]
        if lead.direction:
            lines.append(loc(lead.direction, "title"))
        if promised:
            lines.append(
                gettext("Цена по акции: %(price)s %(currency)s")
                % {"price": f"{promised.hour:.0f}", "currency": promised.currency}
            )
        if lead.goal:
            lines.append(_preview(lead.goal))
        return "\n".join(lines)


def new_message(reader, student, message, files=0, homework=None):
    """Ученик прислал работу или вопрос. С пометкой «#42» — для ответа реплаем.

    `homework` приходит аргументом, а не достаётся из message: за соседними
    объектами этот модуль в базу не ходит. Если работа сдана по домашке,
    в текст уходит и её пометка — тогда ответ репетитора реплаем станет
    «домашка проверена», а не просто ответом в ленте (§10 ТЗ).
    """
    with user_context(reader):
        lines = [
            with_reply_mark(
                gettext("Сообщение в ленте · %(name)s") % {"name": student.full_name},
                student,
                homework,
            )
        ]
        homework_note = homework_line(homework)
        if homework_note:
            lines.append(homework_note)
        if message.text:
            lines += ["", _preview(message.text)]
        if files:
            lines.append(_files(files))
        lines += ["", gettext("Ответьте на это сообщение, чтобы написать ученику.")]
        return "\n".join(lines)


def new_review(reader, review):
    with user_context(reader):
        return "\n".join(
            [
                gettext("Новый отзыв от %(name)s: %(rating)d из 5")
                % {"name": review.student.full_name, "rating": review.rating},
                "",
                _preview(review.text),
            ]
        )


def reschedule_request(reader, request):
    """Запрос ученика на перенос или отмену. Зовётся из переносов (§5 ТЗ).

    Отмена решения не требует и применяется сразу, поэтому про неё написано
    в прошедшем времени: подтверждать репетитору нечего, это уведомление.

    Начинаем со своего слова, а не с имени: имя пишет сам ученик, и «#3 Вася»
    в начале сошло бы за пометку. Самой пометки здесь нет нарочно: решение
    принимают кнопками, а ответ реплаем ушёл бы в ленту, оставив запрос висеть.
    """
    with user_context(reader):
        student = request.lesson.student
        if request.kind == RequestKind.CANCEL:
            head = gettext("Отмена: %(name)s отменил(а) урок %(when)s.") % {
                "name": student.full_name,
                "when": when(request.lesson.starts_at_utc),
            }
        else:
            head = gettext(
                "Запрос: %(name)s просит перенести урок %(when)s на %(wanted)s."
            ) % {
                "name": student.full_name,
                "when": when(request.lesson.starts_at_utc),
                "wanted": when(request.requested_starts_at_utc),
            }
        lines = [head]
        if request.student_comment:
            lines += ["", _preview(request.student_comment)]
        return "\n".join(lines)


def site_failure(reader, summary):
    """Репетитору: что-то сломалось. Подробности ищут в логах по этой строке."""
    with user_context(reader):
        return "\n".join(
            [
                gettext("На сайте или в боте произошёл сбой."),
                "",
                summary,
                "",
                gettext(
                    "Подробности в логах сервера. О таком же сбое напомню не раньше "
                    "чем через час."
                ),
            ]
        )


def telegram_lost(reader):
    """Бота заблокировали или удалили чат. Читают это уже в кабинете."""
    with user_context(reader):
        return gettext(
            "Telegram отключился: бот больше не может вам писать. Уведомления "
            "теперь только здесь. Чтобы вернуть их в чат, подключите Telegram "
            "заново в профиле."
        )


def telegram_linked(reader):
    """К кабинету подключили чат. Читают в кабинете: вдруг это был не хозяин."""
    with user_context(reader):
        name = f" @{reader.telegram_username}" if reader.telegram_username else ""
        return gettext(
            "К кабинету подключён Telegram%(name)s. Если это были не вы, "
            "отключите его в профиле и смените пароль."
        ) % {"name": name}


def telegram_unlinked_with_password(reader):
    """Выдали новый пароль — чат отвязан, подключать надо заново."""
    with user_context(reader):
        return gettext(
            "Вместе с новым паролем Telegram отключился. Подключите его снова "
            "в профиле, чтобы получать напоминания."
        )


# Сколько наложений перечисляем. Дальше — одной строкой.
OVERLAPS_SHOWN = 5


def series_overlap(reader, lessons):
    """Почему серия не встала: чьи уроки уже стоят на это время."""
    with user_context(reader):
        return gettext("На это время уже есть уроки: %(lessons)s") % {
            "lessons": "; ".join(
                f"{lesson.student.full_name}, {when(lesson.starts_at_utc)}"
                for lesson in lessons[:OVERLAPS_SHOWN]
            )
            + ("; …" if len(lessons) > OVERLAPS_SHOWN else "")
        }


def schedule_overlap(reader, pairs):
    """Репетитору: два урока на одно время. Начинаем со своих слов, не с имени."""
    with user_context(reader):
        lines = [gettext("Уроки накладываются, один из них надо перенести:")]
        for first, second in pairs[:OVERLAPS_SHOWN]:
            lines.append(
                gettext("%(when)s: %(first)s и %(second)s")
                % {
                    "when": when(second.starts_at_utc),
                    "first": first.student.full_name,
                    "second": second.student.full_name,
                }
            )
        if len(pairs) > OVERLAPS_SHOWN:
            lines.append(gettext("Все — на странице «Сегодня»."))
        return "\n".join(lines)


def daily_digest(reader, lessons, debtors):
    """Сводка на день: уроки и кто не сдал домашку.

    `debtors` — пары (имя ученика, срок домашки).
    """
    with user_context(reader):
        lines = [gettext("Сводка на день.")]

        lines.append("")
        if lessons:
            lines.append(gettext("Уроки:"))
            for lesson in lessons:
                lines.append(
                    f"• {when(lesson.starts_at_utc)} — {lesson.student.full_name}"
                )
        else:
            lines.append(gettext("Уроков сегодня нет."))

        if debtors:
            lines += ["", gettext("Не сдали домашку:")]
            for name, due_at in debtors:
                lines.append(
                    gettext("• %(name)s — срок был %(day)s")
                    % {"name": name, "day": day(due_at)}
                )
        return "\n".join(lines)


# --- Кнопки под уведомлением -------------------------------------------------

# callback_data строится здесь, а разбирается ботом (bot/handlers/reschedule.py).
# Формат живёт в одном месте нарочно: разъедется — кнопки перестанут работать
# молча, без единой ошибки в логах.
APPROVE = "resched:ok:{pk}"
REJECT = "resched:no:{pk}"


def reschedule_buttons(reader, request_id):
    """«Подтвердить» и «Отклонить» под запросом на перенос (§9 ТЗ).

    Возвращает пары (подпись, callback_data) на языке читателя.
    """
    with user_context(reader):
        return [
            (gettext("Подтвердить перенос"), APPROVE.format(pk=request_id)),
            (gettext("Отклонить"), REJECT.format(pk=request_id)),
        ]
