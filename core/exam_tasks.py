"""Примеры заданий ОГЭ для карты экзамена: по одному на каждый номер.

Взяты из официальных демоверсий ФИПИ, год указан у каждого и виден на сайте.
Числа и ответы — как в оригинале, сверены с ключами. Условия пересказаны, а
чертежи нарисованы заново: на материалах ФИПИ стоит «Все права защищены».
Варианты с самого экзамена не берём: официально их не публикуют.

Лежат в коде, а не в базе, потому что многим нужен свой чертёж
(templates/landing/partials/exam_figure.html). Новая демоверсия выходит осенью:
сверить темы номеров и заменить самые старые задания.

В условиях *x* — математическая буква, «меньше» пишется &lt;: шаблон выводит HTML.
"""

import re
from dataclasses import dataclass

SOURCE_URL = "https://fipi.ru/oge/demoversii-specifikacii-kodifikatory"
GEOMETRY = {15, 16, 17, 18, 19, 23, 24, 25}
FIRST_PART = 19  # дальше задания с полным решением, по два балла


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

    @property
    def text_ru(self):
        return _math(self.condition_ru)

    @property
    def text_es(self):
        return _math(self.condition_es)

    @property
    def is_geometry(self):
        return self.number in GEOMETRY

    @property
    def points(self):
        return 1 if self.number <= FIRST_PART else 2


# Первые пять заданий на экзамене всегда про один общий сюжет.
TYRE_RU = (
    "Шина 205/55 R16 — это ширина 205 мм, высота боковины *H* 55 % от ширины и диск"
    " диаметром *d* 16 дюймов. В дюйме 25,4 мм. "
)
TYRE_ES = (
    "Neumático 205/55 R16: 205 mm de ancho, flanco *H* igual al 55 % del ancho y "
    "llanta de diámetro *d* de 16 pulgadas. Una pulgada son 25,4 mm. "
)

EXAM_TASKS = [
    # Ответ: 195
    ExamTask(
        1,
        2027,
        "Размеры шин",
        "Medidas de neumáticos",
        "В таблице шины, которые завод разрешает ставить на машину. Какая наибольшая "
        "ширина подойдёт к диску на 13 дюймов? Ответ дайте в миллиметрах.",
        "La tabla muestra los neumáticos que la fábrica permite. ¿Cuál es el mayor "
        "ancho posible para una llanta de 13 pulgadas? Respondé en milímetros.",
        "tyre-table",
    ),
    # Ответ: 107,25
    ExamTask(
        2,
        2027,
        "Высота боковины",
        "Altura del flanco",
        TYRE_RU
        + "Найдите высоту боковины шины 165/65 R14 в миллиметрах.",
        TYRE_ES
        + "Hallá la altura del flanco del neumático 165/65 R14 en milímetros.",
        "tyre",
    ),
    # Ответ: 549,8
    ExamTask(
        3,
        2027,
        "Диаметр колеса",
        "Diámetro de la rueda",
        TYRE_RU
        + "Машина выходит с завода на шинах 175/70 R12. Найдите диаметр её колеса в "
        "миллиметрах.",
        TYRE_ES
        + "Un auto sale de fábrica con neumáticos 175/70 R12. Hallá el diámetro de la "
        "rueda en milímetros.",
        "tyre",
    ),
    # Ответ: 2,75
    ExamTask(
        4,
        2027,
        "Сравнить два колеса",
        "Comparar dos ruedas",
        TYRE_RU
        + "Есть два колеса: с шиной 185/60 R13 и с шиной 175/65 R13. На сколько "
        "миллиметров радиус первого меньше?",
        TYRE_ES
        + "Hay dos ruedas: una con neumático 185/60 R13 y otra con 175/65 R13. ¿Cuántos "
        "milímetros menos mide el radio de la primera?",
        "tyre",
    ),
    # Ответ: 1,4
    ExamTask(
        5,
        2027,
        "Проценты",
        "Porcentajes",
        TYRE_RU
        + "Машину с шинами 175/70 R12 переобули в 175/65 R13. На сколько процентов больше"
        " она проедет за один оборот колеса? Округлите до десятых.",
        TYRE_ES
        + "A un auto con neumáticos 175/70 R12 le pusieron 175/65 R13. ¿Qué porcentaje "
        "más avanza en cada vuelta de rueda? Redondeá a décimas.",
        "tyre",
    ),
    # Ответ: 17,5
    ExamTask(
        6,
        2026,
        "Дроби",
        "Fracciones",
        "Вычислите: 1 / (1/30 + 1/42).",
        "Calculá: 1 / (1/30 + 1/42).",
    ),
    # Ответ: 4
    ExamTask(
        7,
        2027,
        "Числа на прямой",
        "Números en la recta",
        "Какая из четырёх точек на прямой соответствует числу √77?<br>1) *A* &emsp; 2) "
        "*B* &emsp; 3) *C* &emsp; 4) *D*",
        "¿Cuál de los cuatro puntos de la recta corresponde al número √77?<br>1) *A* "
        "&emsp; 2) *B* &emsp; 3) *C* &emsp; 4) *D*",
        "line",
    ),
    # Ответ: 49
    ExamTask(
        8,
        2027,
        "Степени",
        "Potencias",
        "Вычислите: (7<sup>8</sup> · 10<sup>6</sup>) / 70<sup>6</sup>.",
        "Calculá: (7<sup>8</sup> · 10<sup>6</sup>) / 70<sup>6</sup>.",
    ),
    # Ответ: 0,5
    ExamTask(
        9,
        2026,
        "Квадратное уравнение",
        "Ecuación cuadrática",
        "Найдите меньший корень уравнения 2*x*² − 3*x* + 1 = 0.",
        "Hallá la menor raíz de la ecuación 2*x*² − 3*x* + 1 = 0.",
    ),
    # Ответ: 0,25
    ExamTask(
        10,
        2026,
        "Вероятность",
        "Probabilidad",
        "Обычный игральный кубик бросили дважды. С какой вероятностью в сумме получится"
        " 3, 4 или 5?",
        "Se tira dos veces un dado común. ¿Cuál es la probabilidad de que la suma sea "
        "3, 4 o 5?",
    ),
    # Ответ: 132
    ExamTask(
        11,
        2027,
        "Графики и формулы",
        "Gráficos y fórmulas",
        "Подберите к каждому графику А, Б, В его формулу.<br>1) *y* = 1/*x* &emsp; 2) "
        "*y* = −*x*² − 2 &emsp; 3) *y* = ½*x*",
        "Elegí la fórmula de cada gráfico, de izquierda a derecha.<br>1) *y* = 1/*x* "
        "&emsp; 2) *y* = −*x*² − 2 &emsp; 3) *y* = ½*x*",
        "graphs",
    ),
    # Ответ: 20
    ExamTask(
        12,
        2026,
        "Расчёт по формуле",
        "Cálculo con una fórmula",
        "Энергию движения считают по формуле *E* = *mv*² / 2, где *m* — масса в "
        "килограммах, *v* — скорость в метрах в секунду. У автомобиля массой 1200 кг "
        "она равна 240 000 Дж. С какой скоростью он едет?",
        "La energía de movimiento es *E* = *mv*² / 2, con *m* en kilogramos y *v* en "
        "metros por segundo. Un auto de 1200 kg tiene 240 000 J. ¿A qué velocidad va?",
    ),
    # Ответ: 4
    ExamTask(
        13,
        2025,
        "Система неравенств",
        "Sistema de inecuaciones",
        "Решите систему из двух неравенств: −8 + 4*x* &gt; 0 и 4 − 3*x* &gt; −8. Какой "
        "ответ верный?<br>1) решений нет<br>2) *x* &lt; 4<br>3) *x* &gt; 2<br>4) 2 &lt;"
        " *x* &lt; 4",
        "Resolvé el sistema de dos inecuaciones: −8 + 4*x* &gt; 0 y 4 − 3*x* &gt; −8. "
        "¿Qué respuesta es correcta?<br>1) no tiene solución<br>2) *x* &lt; 4<br>3) *x*"
        " &gt; 2<br>4) 2 &lt; *x* &lt; 4",
    ),
    # Ответ: 130
    ExamTask(
        14,
        2025,
        "Прогрессия",
        "Progresión",
        "В ущелье бросили камень. За первую секунду он пролетел 6 м, а дальше каждую "
        "секунду пролетал на 10 м больше, чем за предыдущую. Сколько метров он пролетел"
        " за 5 секунд?",
        "Se tira una piedra a un cañón. En el primer segundo cae 6 m y en cada segundo "
        "siguiente, 10 m más que en el anterior. ¿Cuántos metros cae en 5 segundos?",
    ),
    # Ответ: 9
    ExamTask(
        15,
        2026,
        "Прямоугольный треугольник",
        "Triángulo rectángulo",
        "Угол *C* треугольника *ABC* прямой, *AB* = 21, sin *B* = 3/7. Чему равна "
        "сторона *AC*?",
        "El ángulo *C* del triángulo *ABC* es recto, *AB* = 21 y sen *B* = 3/7. ¿Cuánto"
        " mide el lado *AC*?",
        "right-triangle",
    ),
    # Ответ: 24
    ExamTask(
        16,
        2024,
        "Хорда окружности",
        "Cuerda de una circunferencia",
        "В окружности радиуса 13 провели хорду на расстоянии 5 от центра. Чему равна "
        "длина хорды?",
        "En una circunferencia de radio 13 se traza una cuerda a distancia 5 del "
        "centro. ¿Cuánto mide la cuerda?",
        "circle",
    ),
    # Ответ: 15
    ExamTask(
        17,
        2025,
        "Площадь трапеции",
        "Área de un trapecio",
        "Основания равнобедренной трапеции 2 и 8, угол при большем основании 45°. Чему "
        "равна её площадь?",
        "Las bases de un trapecio isósceles miden 2 y 8, y el ángulo de la base mayor, "
        "45°. ¿Cuál es su área?",
        "trapezoid",
    ),
    # Ответ: 5
    ExamTask(
        18,
        2027,
        "Расстояние на клетках",
        "Distancia en la cuadrícula",
        "Сторона клетки равна 1. На каком расстоянии друг от друга отмеченные точки?",
        "El lado de cada cuadrado mide 1. ¿A qué distancia están los puntos marcados?",
        "grid",
    ),
    # Ответ: 1
    ExamTask(
        19,
        2027,
        "Верное утверждение",
        "Afirmación verdadera",
        "Два утверждения ложные, одно верное. Какое?<br>1) Треугольники с одинаковыми "
        "наборами углов подобны.<br>2) У ромба диагонали равны.<br>3) Тангенс острого "
        "угла всегда меньше 1.",
        "Dos afirmaciones son falsas y una es verdadera. ¿Cuál?<br>1) Los triángulos "
        "con los mismos tres ángulos son semejantes.<br>2) Las diagonales de un rombo "
        "son iguales.<br>3) La tangente de un ángulo agudo siempre es menor que 1.",
    ),
    # Ответ: x ≤ −3 или 0 < x ≤ 3
    ExamTask(
        20,
        2027,
        "Неравенство с решением",
        "Inecuación con desarrollo",
        "Решите неравенство *x* ≤ 9/*x*.",
        "Resolvé la inecuación *x* ≤ 9/*x*.",
    ),
    # Ответ: 87 %
    ExamTask(
        21,
        2026,
        "Задача на растворы",
        "Problema de mezclas",
        "В первом сосуде 10 кг раствора кислоты, во втором 16 кг, крепость у них "
        "разная. Если слить всё вместе, кислоты будет 55 %. Если взять растворы "
        "поровну, её будет 61 %. Сколько процентов кислоты в первом сосуде?",
        "Un recipiente tiene 10 kg de solución ácida y otro, 16 kg, con distinta "
        "concentración. Si se junta todo, queda al 55 %. Si se toman partes iguales, "
        "queda al 61 %. ¿Qué porcentaje de ácido hay en el primero?",
    ),
    # Ответ: m = −9
    ExamTask(
        22,
        2026,
        "График с модулем",
        "Gráfico con módulo",
        "Постройте график функции *y* = (*x*² + 3*x*) · |*x*| / (*x* + 3). При каких "
        "*m* прямая *y = m* его не пересекает?",
        "Graficá la función *y* = (*x*² + 3*x*) · |*x*| / (*x* + 3). ¿Para qué valores "
        "de *m* la recta *y = m* no corta el gráfico?",
    ),
    # Ответ: 13
    ExamTask(
        23,
        2027,
        "Биссектрисы в трапеции",
        "Bisectrices en un trapecio",
        "*AB* — боковая сторона трапеции *ABCD*. Биссектрисы углов *A* и *B* "
        "встречаются в точке *F*, при этом *AF* = 12, *BF* = 5. Чему равна *AB*?",
        "*AB* es un lado no paralelo del trapecio *ABCD*. Las bisectrices de los "
        "ángulos *A* y *B* se cortan en *F*, con *AF* = 12 y *BF* = 5. ¿Cuánto mide "
        "*AB*?",
        "bisectors",
    ),
    # Ответ: треугольники AED и BEC равны по трём сторонам, значит ∠A = ∠B = 90°
    ExamTask(
        24,
        2024,
        "Доказательство",
        "Demostración",
        "*E* — середина стороны *AB* параллелограмма *ABCD*, и до вершин *C* и *D* от "
        "неё одинаковое расстояние. Докажите, что параллелограмм — прямоугольник.",
        "*E* es el punto medio del lado *AB* del paralelogramo *ABCD* y está a la misma"
        " distancia de los vértices *C* y *D*. Demostrá que el paralelogramo es un "
        "rectángulo.",
    ),
    # Ответ: 168
    ExamTask(
        25,
        2026,
        "Площадь параллелограмма",
        "Área de un paralelogramo",
        "В параллелограмме *ABCD* провели диагональ *AC* и в треугольник *ABC* вписали "
        "окружность с центром *O*. От *O* до точки *A* расстояние 5, до прямой *AD* — "
        "4, до прямой *AC* — 3. Чему равна площадь параллелограмма?",
        "En el paralelogramo *ABCD* se traza la diagonal *AC* y en el triángulo *ABC* "
        "se inscribe una circunferencia de centro *O*. De *O* al punto *A* hay 5; a la "
        "recta *AD*, 4; a la recta *AC*, 3. ¿Cuál es el área del paralelogramo?",
    ),
]
