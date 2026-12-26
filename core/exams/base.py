"""Из чего состоит карта экзамена на странице направления.

Задания взяты из официальных демоверсий ФИПИ, год указан у каждого и виден на
сайте. Числа и ответы — как в оригинале, сверены с ключами. Условия пересказаны,
а чертежи нарисованы заново: на материалах ФИПИ стоит «Все права защищены».
Варианты с самого экзамена не берём: официально их не публикуют.

Лежат в коде, а не в базе, потому что многим нужен свой чертёж
(templates/landing/partials/exam_figure.html).

Проверять каждый год: в конце августа выходит новая демоверсия (сверить темы
номеров, заменить самые старые задания), в феврале — шкала оценок.

В условиях *x* — математическая буква, «меньше» пишется &lt;: шаблон выводит HTML.
"""

import re
from dataclasses import dataclass, replace

SOURCE_URL = "https://fipi.ru/oge/demoversii-specifikacii-kodifikatory"


def _math(text):
    """*AB* → курсив для математических букв."""
    return re.sub(r"\*([^*]+)\*", r'<i class="math">\1</i>', text)


@dataclass(frozen=True)
class ExamTask:
    number: int
    year: int  # год демоверсии
    title_ru: str
    title_es: str
    condition_ru: str
    condition_es: str
    figure: str = ""
    points: int = 1
    is_accent: bool = False  # красная клетка: геометрия или работа за компьютером

    @property
    def text_ru(self):
        return _math(self.condition_ru)

    @property
    def text_es(self):
        return _math(self.condition_es)


@dataclass(frozen=True)
class Grade:
    """Отметка и сколько баллов для неё нужно."""

    mark: int
    low: int
    high: int

    @property
    def width(self):
        """Доля полосы на шкале: сколько разных сумм баллов дают эту отметку."""
        return self.high - self.low + 1


@dataclass(frozen=True)
class Exam:
    tasks: list
    summary: str
    facts: str
    legend: str
    legend_accent: str
    structure: str
    scale: list
    scale_note: str
    source: str = SOURCE_URL


def graded(tasks, points, accent):
    """Проставить баллы и цвет клетки. Кого нет в points, тот стоит один балл."""
    return [
        replace(task, points=points.get(task.number, 1), is_accent=task.number in accent)
        for task in tasks
    ]
