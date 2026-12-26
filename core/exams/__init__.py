"""Карты экзаменов. Ключ — адрес страницы направления (Direction.slug)."""

from core.exams.informatics import INFORMATICS
from core.exams.mathematics import MATHEMATICS

EXAMS = {"oge": MATHEMATICS, "oge-informatics": INFORMATICS}
