"""Примеры заданий ОГЭ для карты экзамена: по одному на каждый номер.

Условия составлены для сайта по образцу демоверсии, а не взяты из вариантов:
выдавать их за задачи прошлых лет нельзя. Лежат в коде, а не в базе, потому
что почти к каждой нужен свой чертёж (templates/landing/partials/exam_figure.html).

Каждый год сверять темы номеров с новой демоверсией: она выходит в августе.
Тексты — свои, поэтому в шаблоне выводятся как HTML: «меньше» пишется &lt;.
"""

from dataclasses import dataclass

GEOMETRY = {15, 16, 17, 18, 19, 23, 24, 25}
FIRST_PART = 19  # дальше задания с полным решением, по два балла


@dataclass(frozen=True)
class ExamTask:
    number: int
    title_ru: str
    title_es: str
    text_ru: str
    text_es: str
    figure: str = ""

    @property
    def is_geometry(self):
        return self.number in GEOMETRY

    @property
    def points(self):
        return 1 if self.number <= FIRST_PART else 2


# Первые пять заданий на экзамене всегда про один общий сюжет.
PLAN_RU = "На плане дачный участок, сторона клетки равна 2 м. "
PLAN_ES = "En el plano hay un terreno; el lado de cada cuadrado mide 2 m. "

EXAM_TASKS = [
    # Ответ: 3214
    ExamTask(
        1, "План участка", "Plano de un terreno",
        PLAN_RU + "Слева от ворот стоит гараж, справа — жилой дом. В дальнем правом "
        "углу баня, в дальнем левом — теплица. Какими цифрами обозначены гараж, баня, "
        "теплица и дом? Запишите четыре цифры в этом порядке.",
        PLAN_ES + "A la izquierda del portón está el garaje y a la derecha, la casa. En "
        "la esquina derecha del fondo está el sauna y en la izquierda, el invernadero. "
        "¿Con qué números están marcados el garaje, el sauna, el invernadero y la casa? "
        "Escribí las cuatro cifras en ese orden.",
        "plan",
    ),
    # Ответ: 24 плитки, 3 упаковки
    ExamTask(
        2, "Сколько упаковок купить", "Cuántos paquetes comprar",
        PLAN_RU + "Площадку 4 × 6 м между гаражом и домом выложат плиткой 1 × 1 м. "
        "Плитку продают упаковками по 10 штук. Сколько упаковок нужно купить?",
        PLAN_ES + "El patio de 4 × 6 m entre el garaje y la casa se cubre con baldosas de "
        "1 × 1 m. Se venden en paquetes de 10. ¿Cuántos paquetes hay que comprar?",
        "plan",
    ),
    # Ответ: 48
    ExamTask(
        3, "Площадь на плане", "Área en el plano",
        PLAN_RU + "Жилой дом обозначен цифрой 4. Какую площадь он занимает? "
        "Ответ дайте в квадратных метрах.",
        PLAN_ES + "La casa está marcada con el número 4. ¿Qué superficie ocupa? "
        "Respondé en metros cuadrados.",
        "plan",
    ),
    # Ответ: 10 (катеты 3 и 4 клетки, гипотенуза 5 клеток)
    ExamTask(
        4, "Расстояние на плане", "Distancia en el plano",
        PLAN_RU + "Гараж обозначен цифрой 3, баня — цифрой 2. Найдите расстояние между "
        "их ближайшими точками по прямой. Ответ дайте в метрах.",
        PLAN_ES + "El garaje está marcado con el número 3 y el sauna, con el 2. Hallá la "
        "distancia en línea recta entre sus puntos más cercanos. Respondé en metros.",
        "plan",
    ),
    # Ответ: 20 400 (в первом магазине 24 · 750 + 2500 = 20 500)
    ExamTask(
        5, "Где выгоднее", "Dónde conviene comprar",
        "Для участка нужно 24 м² плитки. В первом магазине она стоит 750 ₽ за м², "
        "доставка — 2500 ₽. Во втором — 850 ₽ за м², доставка бесплатная. Сколько "
        "рублей стоит самый дешёвый вариант вместе с доставкой?",
        "Hacen falta 24 m² de baldosas. En la primera tienda cuestan 750 ₽ por m² y el "
        "envío, 2500 ₽. En la segunda, 850 ₽ por m² con envío gratis. ¿Cuántos rublos "
        "cuesta la opción más barata con el envío incluido?",
    ),
    # Ответ: 3,85
    ExamTask(
        6, "Дроби", "Fracciones",
        "Найдите значение выражения 9/4 + 8/5. Ответ запишите десятичной дробью.",
        "Calculá 9/4 + 8/5. Escribí el resultado como número decimal.",
    ),
    # Ответ: 3 (√31 ≈ 5,57)
    ExamTask(
        7, "Числа на прямой", "Números en la recta",
        "Одно из четырёх чисел отмечено на прямой точкой <i class=\"math\">A</i>. Какое? "
        "<br>1) √19 &emsp; 2) √23 &emsp; 3) √31 &emsp; 4) √38",
        "Uno de estos cuatro números está marcado en la recta con el punto "
        "<i class=\"math\">A</i>. ¿Cuál? "
        "<br>1) √19 &emsp; 2) √23 &emsp; 3) √31 &emsp; 4) √38",
        "line",
    ),
    # Ответ: 30
    ExamTask(
        8, "Корни и степени", "Raíces y potencias",
        "Найдите значение выражения √12 · √75.",
        "Calculá √12 · √75.",
    ),
    # Ответ: 8 (второй корень −3)
    ExamTask(
        9, "Уравнение", "Ecuación",
        "Решите уравнение <i class=\"math\">x</i>² − 5<i class=\"math\">x</i> − 24 = 0. "
        "Если корней несколько, запишите больший.",
        "Resolvé la ecuación <i class=\"math\">x</i>² − 5<i class=\"math\">x</i> − 24 = 0. "
        "Si hay varias raíces, escribí la mayor.",
    ),
    # Ответ: 0,85
    ExamTask(
        10, "Вероятность", "Probabilidad",
        "На зачёте 40 билетов, Оля не выучила 6 из них. Найдите вероятность того, что "
        "ей попадётся выученный билет.",
        "En una prueba hay 40 temas y Olga no estudió 6 de ellos. Hallá la probabilidad "
        "de que le toque un tema estudiado.",
    ),
    # Ответ: 231
    ExamTask(
        11, "Графики", "Gráficos",
        "На рисунках графики функций <i class=\"math\">y = kx + b</i>. Для каждого "
        "графика А, Б, В выберите знаки коэффициентов. "
        "<br>1) <i class=\"math\">k</i> &gt; 0, <i class=\"math\">b</i> &lt; 0 "
        "<br>2) <i class=\"math\">k</i> &lt; 0, <i class=\"math\">b</i> &gt; 0 "
        "<br>3) <i class=\"math\">k</i> &gt; 0, <i class=\"math\">b</i> &gt; 0",
        "En los dibujos hay gráficos de funciones <i class=\"math\">y = kx + b</i>. Para "
        "cada uno, de izquierda a derecha, elegí los signos de los coeficientes. "
        "<br>1) <i class=\"math\">k</i> &gt; 0, <i class=\"math\">b</i> &lt; 0 "
        "<br>2) <i class=\"math\">k</i> &lt; 0, <i class=\"math\">b</i> &gt; 0 "
        "<br>3) <i class=\"math\">k</i> &gt; 0, <i class=\"math\">b</i> &gt; 0",
        "graphs",
    ),
    # Ответ: −13
    ExamTask(
        12, "Расчёт по формуле", "Cálculo con una fórmula",
        "Градусы Цельсия переводят в градусы Фаренгейта по формуле "
        "<i class=\"math\">F</i> = 1,8<i class=\"math\">C</i> + 32. Сколько градусов по "
        "Фаренгейту в −25 градусах по Цельсию?",
        "Los grados Celsius se pasan a Fahrenheit con la fórmula "
        "<i class=\"math\">F</i> = 1,8<i class=\"math\">C</i> + 32. ¿A cuántos grados "
        "Fahrenheit equivalen −25 grados Celsius?",
    ),
    # Ответ: 1
    ExamTask(
        13, "Неравенство", "Inecuación",
        "Решите неравенство 4<i class=\"math\">x</i> − 3 ≤ 9<i class=\"math\">x</i> + 12 "
        "и выберите верный ответ. "
        "<br>1) <i class=\"math\">x</i> ≥ −3 &emsp; 2) <i class=\"math\">x</i> ≤ −3 "
        "<br>3) <i class=\"math\">x</i> ≥ 3 &emsp; 4) <i class=\"math\">x</i> ≤ 3",
        "Resolvé la inecuación 4<i class=\"math\">x</i> − 3 ≤ 9<i class=\"math\">x</i> + 12 "
        "y elegí la respuesta correcta. "
        "<br>1) <i class=\"math\">x</i> ≥ −3 &emsp; 2) <i class=\"math\">x</i> ≤ −3 "
        "<br>3) <i class=\"math\">x</i> ≥ 3 &emsp; 4) <i class=\"math\">x</i> ≤ 3",
    ),
    # Ответ: 348
    ExamTask(
        14, "Прогрессия", "Progresión",
        "В кинозале 12 рядов. В первом 18 мест, а в каждом следующем на 2 места больше, "
        "чем в предыдущем. Сколько всего мест в зале?",
        "Una sala de cine tiene 12 filas. En la primera hay 18 asientos y en cada "
        "siguiente, 2 más que en la anterior. ¿Cuántos asientos hay en total?",
    ),
    # Ответ: 20
    ExamTask(
        15, "Прямоугольный треугольник", "Triángulo rectángulo",
        "В треугольнике <i class=\"math\">ABC</i> угол <i class=\"math\">C</i> равен 90°, "
        "<i class=\"math\">BC</i> = 8, sin <i class=\"math\">A</i> = 0,4. "
        "Найдите <i class=\"math\">AB</i>.",
        "En el triángulo <i class=\"math\">ABC</i> el ángulo <i class=\"math\">C</i> mide "
        "90°, <i class=\"math\">BC</i> = 8 y sen <i class=\"math\">A</i> = 0,4. "
        "Hallá <i class=\"math\">AB</i>.",
        "right-triangle",
    ),
    # Ответ: 56
    ExamTask(
        16, "Окружность", "Circunferencia",
        "Центр окружности, описанной около треугольника <i class=\"math\">ABC</i>, лежит "
        "на стороне <i class=\"math\">AB</i>. Угол <i class=\"math\">BAC</i> равен 34°. "
        "Найдите угол <i class=\"math\">ABC</i>. Ответ дайте в градусах.",
        "El centro de la circunferencia circunscrita al triángulo "
        "<i class=\"math\">ABC</i> está sobre el lado <i class=\"math\">AB</i>. El ángulo "
        "<i class=\"math\">BAC</i> mide 34°. Hallá el ángulo <i class=\"math\">ABC</i> "
        "en grados.",
        "circle",
    ),
    # Ответ: 10
    ExamTask(
        17, "Ромб", "Rombo",
        "Диагонали ромба равны 12 и 16. Найдите сторону ромба.",
        "Las diagonales de un rombo miden 12 y 16. Hallá el lado.",
        "rhombus",
    ),
    # Ответ: 20
    ExamTask(
        18, "Фигура на клетках", "Figura en la cuadrícula",
        "На клетчатой бумаге с размером клетки 1 × 1 изображена трапеция. "
        "Найдите её площадь.",
        "En una cuadrícula de 1 × 1 está dibujado un trapecio. Hallá su área.",
        "grid",
    ),
    # Ответ: 3
    ExamTask(
        19, "Верное утверждение", "Afirmación verdadera",
        "Какое из утверждений верно? "
        "<br>1) Все равнобедренные треугольники подобны. "
        "<br>2) В любой прямоугольник можно вписать окружность. "
        "<br>3) Диагонали прямоугольника равны.",
        "¿Cuál de estas afirmaciones es verdadera? "
        "<br>1) Todos los triángulos isósceles son semejantes. "
        "<br>2) En cualquier rectángulo se puede inscribir una circunferencia. "
        "<br>3) Las diagonales de un rectángulo son iguales.",
    ),
    # Ответ: −3; −2; 2
    ExamTask(
        20, "Уравнение с решением", "Ecuación con desarrollo",
        "Решите уравнение <i class=\"math\">x</i>³ + 3<i class=\"math\">x</i>² − "
        "4<i class=\"math\">x</i> − 12 = 0.",
        "Resolvé la ecuación <i class=\"math\">x</i>³ + 3<i class=\"math\">x</i>² − "
        "4<i class=\"math\">x</i> − 12 = 0.",
    ),
    # Ответ: 16 км/ч (60 / 20 + 60 / 12 = 8)
    ExamTask(
        21, "Задача на движение", "Problema de movimiento",
        "Катер прошёл 60 км по течению реки и вернулся обратно, потратив на весь путь "
        "8 часов. Скорость течения 4 км/ч. Найдите скорость катера в неподвижной воде.",
        "Una lancha recorrió 60 km río abajo y volvió; todo el viaje duró 8 horas. La "
        "corriente va a 4 km/h. Hallá la velocidad de la lancha en aguas quietas.",
    ),
    # Ответ: m = 1
    ExamTask(
        22, "График с модулем", "Gráfico con módulo",
        "Постройте график функции <i class=\"math\">y</i> = |<i class=\"math\">x</i>² − "
        "4<i class=\"math\">x</i> + 3|. При каких <i class=\"math\">m</i> прямая "
        "<i class=\"math\">y = m</i> имеет с графиком ровно три общие точки?",
        "Graficá la función <i class=\"math\">y</i> = |<i class=\"math\">x</i>² − "
        "4<i class=\"math\">x</i> + 3|. ¿Para qué valores de <i class=\"math\">m</i> la "
        "recta <i class=\"math\">y = m</i> tiene exactamente tres puntos en común con "
        "el gráfico?",
    ),
    # Ответ: 10 (MB = 25 · 12 / 20 = 15)
    ExamTask(
        23, "Подобные треугольники", "Triángulos semejantes",
        "Прямая, параллельная стороне <i class=\"math\">AC</i> треугольника "
        "<i class=\"math\">ABC</i>, пересекает стороны <i class=\"math\">AB</i> и "
        "<i class=\"math\">BC</i> в точках <i class=\"math\">M</i> и "
        "<i class=\"math\">N</i>. Найдите <i class=\"math\">AM</i>, если "
        "<i class=\"math\">MN</i> = 12, <i class=\"math\">AC</i> = 20, "
        "<i class=\"math\">AB</i> = 25.",
        "Una recta paralela al lado <i class=\"math\">AC</i> del triángulo "
        "<i class=\"math\">ABC</i> corta los lados <i class=\"math\">AB</i> y "
        "<i class=\"math\">BC</i> en los puntos <i class=\"math\">M</i> y "
        "<i class=\"math\">N</i>. Hallá <i class=\"math\">AM</i> si "
        "<i class=\"math\">MN</i> = 12, <i class=\"math\">AC</i> = 20 y "
        "<i class=\"math\">AB</i> = 25.",
        "similar",
    ),
    # Решение: ∠DAK = ∠KAB = ∠DKA, поэтому DK = AD. Так же CK = BC = AD.
    ExamTask(
        24, "Доказательство", "Demostración",
        "Биссектрисы углов <i class=\"math\">A</i> и <i class=\"math\">B</i> "
        "параллелограмма <i class=\"math\">ABCD</i> пересекаются в точке "
        "<i class=\"math\">K</i>, которая лежит на стороне <i class=\"math\">CD</i>. "
        "Докажите, что <i class=\"math\">K</i> — середина <i class=\"math\">CD</i>.",
        "Las bisectrices de los ángulos <i class=\"math\">A</i> y <i class=\"math\">B</i> "
        "del paralelogramo <i class=\"math\">ABCD</i> se cortan en un punto "
        "<i class=\"math\">K</i> del lado <i class=\"math\">CD</i>. Demostrá que "
        "<i class=\"math\">K</i> es el punto medio de <i class=\"math\">CD</i>.",
        "parallelogram",
    ),
    # Ответ: 1,44 (1/√r = 1/√4 + 1/√9)
    ExamTask(
        25, "Три окружности", "Tres circunferencias",
        "Окружности радиусов 4 и 9 касаются друг друга внешним образом и касаются одной "
        "прямой. Между ними и прямой вписана третья окружность, которая касается обеих "
        "окружностей и прямой. Найдите её радиус.",
        "Dos circunferencias de radios 4 y 9 son tangentes exteriormente y ambas son "
        "tangentes a una misma recta. Entre ellas y la recta hay una tercera, tangente a "
        "las dos y a la recta. Hallá su radio.",
        "circles",
    ),
]
