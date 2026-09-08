"""Разбор callback_data. Ей нельзя верить.

callback_data приходит от клиента и подделывается ровно так же легко, как
поле формы: в апдейт кладётся любая строка, а то, что кнопку рисовали мы,
ничего не гарантирует. Поэтому всё, что мы отсюда достаём, проверяется —
как форма проверяет то, что пришло в POST.

До этого модуля хендлеры звали int() прямо на куске строки. «review:rate:99»
клал в базу оценку 99 мимо валидаторов поля, а «review:author:AAAA…» ронял
хендлер ошибкой базы: строка не влезала в поле.
"""


def tail(data):
    """Последняя часть после двоеточия: «review:rate:5» → «5»."""
    return (data or "").rsplit(":", 1)[-1]


def number(data, allowed=None):
    """Число из хвоста. None, если это не число или не из списка допустимых.

    `allowed` — то, что вообще может прийти, если это известно заранее:
    оценка бывает от одного до пяти и никакой другой.
    """
    try:
        value = int(tail(data))
    except (TypeError, ValueError):
        return None
    if allowed is not None and value not in allowed:
        return None
    return value


def choice(data, allowed):
    """Строка из хвоста, если она есть среди допустимых. Иначе None."""
    value = tail(data)
    return value if value in allowed else None
