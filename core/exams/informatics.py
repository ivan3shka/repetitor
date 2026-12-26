"""ОГЭ по информатике: 16 заданий и всё, что о них сказано на карте экзамена.

Длительность, задания и баллы сверены с демоверсией и спецификацией 2027 года,
шкала — с письмом Рособрнадзора от 25.02.2026 № 02-20 (таблица 11).
Как устроены условия — в base.py.

В испанских условиях русских букв быть не должно, поэтому там, где задание
держится на словах, список слов свой, а ответ и ход решения те же.
"""

from django.utils.translation import gettext_lazy as _

from core.exams.base import Exam, ExamTask, Grade, graded

TASKS = [
    # Ответ: физика (16 байт — это 8 символов, два из них — запятая и пробел)
    ExamTask(
        1,
        2027,
        "Вычеркнутый предмет",
        "La materia tachada",
        "Каждый символ занимает 16 бит. Вова записал в строку школьные предметы: ОБЖ, "
        "химия, физика, алгебра, биология, география, литература, информатика. Потом "
        "один предмет вычеркнул вместе с лишними запятой и пробелом, и текст стал "
        "короче на 16 байт. Какой предмет он вычеркнул?",
        "Cada símbolo ocupa 16 bits. Vova anotó en una línea sus materias: arte, "
        "química, física, álgebra, biología, geografía, literatura, informática. "
        "Después tachó una junto con la coma y el espacio que sobraban, y el texto "
        "quedó 16 bytes más corto. ¿Qué materia tachó?",
    ),
    # Ответ: АДЖЛДЛАЛ
    ExamTask(
        2,
        2026,
        "Радиограмма",
        "Un radiograma",
        "В радиограмме пропали промежутки между буквами. Известно только, что в ней "
        "нет других букв, кроме пяти из таблицы. Восстановите текст.",
        "En el radiograma se perdieron los espacios entre letras. Solo se sabe que no "
        "hay más letras que las cinco de la tabla. Recuperá el texto.",
        "morse",
    ),
    # Ответ: 8
    ExamTask(
        3,
        2027,
        "Ложное высказывание",
        "Una proposición falsa",
        "При каком наименьшем натуральном *x* это высказывание ложно?<br>"
        "(НЕ (*x* ≥ 6) И НЕ (*x* = 5)) ИЛИ (*x* ≤ 7)",
        "¿Cuál es el menor número natural *x* para el que esta proposición es falsa?<br>"
        "(NO (*x* ≥ 6) Y NO (*x* = 5)) O (*x* ≤ 7)",
    ),
    # Ответ: 9 (A–C–D–E–F)
    ExamTask(
        4,
        2027,
        "Кратчайший путь",
        "El camino más corto",
        "В таблице — длины дорог между пунктами в километрах. Пустая клетка значит, что "
        "прямой дороги нет. Какова длина кратчайшего пути из *A* в *F*, если в каждом "
        "пункте можно побывать только один раз?",
        "La tabla da el largo de los caminos entre los puntos, en kilómetros. Una celda "
        "vacía significa que no hay camino directo. ¿Cuánto mide el camino más corto "
        "de *A* a *F* si por cada punto se puede pasar una sola vez?",
        "roads-table",
    ),
    # Ответ: 11222
    ExamTask(
        5,
        2026,
        "Исполнитель Квадратор",
        "El ejecutor Cuadrador",
        "Квадратор знает две команды: 1 — возвести число в квадрат, 2 — прибавить 1. "
        "Получите из числа 3 число 84 не больше чем за пять команд. В ответ запишите "
        "номера команд по порядку.",
        "El Cuadrador conoce dos comandos: 1, elevar el número al cuadrado; 2, sumar 1. "
        "Obtené 84 a partir de 3 en cinco comandos como máximo. Anotá los números de "
        "los comandos en orden.",
    ),
    # Ответ: 10
    ExamTask(
        6,
        2027,
        "Программа с параметром",
        "Un programa con parámetro",
        "Программу запустили девять раз. Числа *s* и *t* были такими: (1, 2), (11, 2), "
        "(1, 12), (11, 12), (−11, −12), (−11, 12), (−12, 11), (10, 10), (10, 5). При "
        "каком целом *A* она пять раз напечатает YES?",
        "El programa se ejecutó nueve veces. Los números *s* y *t* fueron: (1, 2), "
        "(11, 2), (1, 12), (11, 12), (−11, −12), (−11, 12), (−12, 11), (10, 10), "
        "(10, 5). ¿Con qué número entero *A* imprime YES cinco veces?",
        "code",
    ),
    # Ответ: 6231457
    ExamTask(
        7,
        2025,
        "Адрес файла",
        "La dirección de un archivo",
        "Файл hello.jpg лежит на сервере home.info, доступ к нему — по протоколу ftp. "
        "Адрес разрезали на семь кусочков. Сложите их по порядку и запишите номера.",
        "El archivo hello.jpg está en el servidor home.info y se accede por el protocolo "
        "ftp. La dirección se cortó en siete partes. Ordenalas y anotá los números.",
        "address",
    ),
    # Ответ: 110
    ExamTask(
        8,
        2025,
        "Запросы в поиске",
        "Consultas en un buscador",
        "В запросах & значит «и», а | — «или». В таблице сказано, сколько тысяч страниц "
        "нашлось по каждому. Сколько тысяч найдётся по запросу Волга & Ока & Кама?",
        "En las consultas, & significa «y», y | significa «o». La tabla dice cuántos "
        "miles de páginas se encontraron con cada una. ¿Cuántos miles se encuentran con "
        "la consulta Volga & Oka & Kama?",
        "queries",
    ),
    # Ответ: 7
    ExamTask(
        9,
        2027,
        "Сколько путей",
        "Cuántos caminos",
        "Семь городов соединены дорогами с односторонним движением, стрелка показывает "
        "куда. Сколько разных путей ведёт из *A* в *G*?",
        "Siete ciudades están unidas por caminos de una sola mano; la flecha muestra "
        "hacia dónde. ¿Cuántos caminos distintos llevan de *A* a *G*?",
        "graph",
    ),
    # Ответ: 904
    ExamTask(
        10,
        2026,
        "Системы счисления",
        "Sistemas de numeración",
        "Сложите три числа из разных систем счисления: 110111<sub>2</sub> + "
        "1101<sub>8</sub> + 110<sub>16</sub>. Ответ запишите в десятичной.",
        "Sumá tres números de distintos sistemas de numeración: 110111<sub>2</sub> + "
        "1101<sub>8</sub> + 110<sub>16</sub>. Respondé en el sistema decimal.",
    ),
    # Ответ: городовой (рассказ «Хамелеон»)
    ExamTask(
        11,
        2027,
        "Поиск по текстам",
        "Buscar en los textos",
        "В одном из произведений Чехова есть герой по фамилии Елдырин. Тексты лежат в "
        "папке на компьютере. Найдите поиском, какая у него должность. Папка есть в "
        "архиве демоверсии.",
        "En una de las obras de Chéjov hay un personaje de apellido Yeldyrin. Los textos "
        "están en una carpeta de la computadora. Encontrá con el buscador qué cargo "
        "tiene. La carpeta está en el archivo de la versión de demostración.",
    ),
    # Ответ: 8
    ExamTask(
        12,
        2026,
        "Поиск файлов",
        "Buscar archivos",
        "Сколько всего файлов .htm и .tiff лежит в трёх папках: «Верещагин» и «Малевич» "
        "из каталога «Живопись» и «Лермонтов» из каталога «Поэзия»? Папки есть в архиве "
        "демоверсии.",
        "¿Cuántos archivos .htm y .tiff hay en total en tres carpetas: «Vereshchagin» y "
        "«Malévich», del catálogo «Pintura», y «Lérmontov», del catálogo «Poesía»? Las "
        "carpetas están en el archivo de la versión de demostración.",
    ),
    # Ответа нет: работу оценивают по критериям
    ExamTask(
        13,
        2027,
        "Презентация",
        "Una presentación",
        "Соберите из готовых текстов и фотографий презентацию о леопарде: титульный "
        "слайд и ещё два по макету. Вместо неё можно выбрать другое задание: набрать и "
        "оформить документ по образцу.",
        "Armá con textos y fotos ya preparados una presentación sobre el leopardo: la "
        "portada y dos diapositivas más según el modelo. En su lugar se puede elegir "
        "otro ejercicio: escribir un documento y darle formato según una muestra.",
        "slides",
    ),
    # Ответ: 107; 230,63; диаграмма 219 : 198 : 210
    ExamTask(
        14,
        2027,
        "Таблица на тысячу строк",
        "Una tabla de mil filas",
        "В таблице баллы тысячи участников олимпиады. Сколько восьмиклассников набрали "
        "больше 210? Каков средний балл у школы № 2? Постройте круговую диаграмму: "
        "сколько участников из 7, 8 и 9 классов. Таблица есть в архиве демоверсии.",
        "La tabla tiene los puntos de mil participantes de una olimpíada. ¿Cuántos "
        "alumnos de 8.º sacaron más de 210? ¿Cuál es el promedio de la escuela N.º 2? "
        "Hacé un gráfico circular con los participantes de 7.º, 8.º y 9.º. La tabla está "
        "en el archivo de la versión de demostración.",
        "olympiad",
    ),
    # Ответ: пока справа стена — закрасить, вверх, вправо; закрасить, вправо, вниз;
    # пока слева стена — закрасить, вправо, вниз
    ExamTask(
        15,
        2027,
        "Робот на лестнице",
        "El Robot en la escalera",
        "Лестница поднимается, а потом спускается. Сколько в ней ступеней, неизвестно. "
        "Робот стоит на нижней слева. Напишите алгоритм, который закрасит все клетки на "
        "ступенях и только их. Он должен работать для любой такой лестницы.",
        "La escalera sube y después baja. No se sabe cuántos escalones tiene. El Robot "
        "está en el de abajo a la izquierda. Escribí un algoritmo que pinte todas las "
        "celdas sobre los escalones y solo esas. Tiene que servir para cualquier "
        "escalera así.",
        "robot",
    ),
    # Ответ: программа; на примере из условия печатает 10.0 и 2
    ExamTask(
        16,
        2025,
        "Программа про погоду",
        "Un programa sobre el clima",
        "Ученики записывали температуру несколько дней, от 1 до 31. Программа получает "
        "число дней, затем температуру за каждый. Она должна напечатать среднюю "
        "температуру тех дней, когда было выше нуля, и сколько их. Хотя бы один такой "
        "день есть.",
        "Los alumnos anotaron la temperatura durante varios días, de 1 a 31. El programa "
        "recibe la cantidad de días y después la temperatura de cada uno. Tiene que "
        "imprimir la temperatura media de los días sobre cero y cuántos fueron. Hay al "
        "menos uno.",
        "io",
    ),
]

INFORMATICS = Exam(
    tasks=graded(TASKS, points={13: 2, 14: 3, 15: 2, 16: 2}, accent=set(range(11, 17))),
    summary=_("16 заданий с примерами и сколько баллов нужно на каждую оценку"),
    facts=_("16 заданий, 150 минут, максимум 21 балл"),
    legend=_("Без компьютера: 1–10"),
    legend_accent=_("За компьютером: 11–16"),
    structure=_(
        "Первые 12 заданий — с коротким ответом, по баллу за каждое. В последних "
        "четырёх сдают файл: за 14-е три балла, за остальные по два."
    ),
    scale=[Grade(2, 0, 4), Grade(3, 5, 10), Grade(4, 11, 16), Grade(5, 17, 21)],
    scale_note=_(
        "Для «3» хватает половины заданий без компьютера. "
        "Шкала 2026 года: на 2027 год её объявят ближе к экзамену."
    ),
)
