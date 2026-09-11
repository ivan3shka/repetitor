"""Накопитель отправки: несколько сообщений подряд — одна работа в ленте.

Раньше каждое сообщение уходило репетитору отдельно. Ученик фотографирует
тетрадь страницу за страницей, дописывает вопрос — и в ленте появляется пять
записей об одной и той же работе. Альбом такое уже склеивает (bot/albums.py),
но только тот, что телеграм прислал одной пачкой; пять отдельных снимков
пачкой не считаются.

Поэтому присланное копится в черновике, а в ленту уходит одним сообщением:
по кнопке «Отправить» или само через AUTO_SEND_DELAY. Таймер обязателен —
без него работа, которую человек прислал и забыл подтвердить, так и осталась
бы лежать в памяти бота, а ученик был бы уверен, что она ушла.

Черновики лежат в памяти процесса, как и состояния шагов (см. build_dispatcher):
живут они минуты. Перезапуск бота их теряет — потому таймер и короткий.
"""

import asyncio
import logging
from dataclasses import dataclass, field

from core import files as files_module

logger = logging.getLogger(__name__)

# Сколько ждём, прежде чем отправить накопленное самим. Две минуты — столько,
# чтобы успеть дофотографировать следующую страницу, и не столько, чтобы
# человек ушёл из чата, забыв нажать кнопку.
AUTO_SEND_DELAY = 120.0


@dataclass
class Draft:
    """Что ученик прислал и ещё не отправил."""

    texts: list = field(default_factory=list)
    files: list = field(default_factory=list)
    homework_id: int = None
    # Задача автоотправки. Живёт, пока черновик не забрали.
    timer: asyncio.Task = None

    @property
    def text(self):
        """Всё написанное — по строке на сообщение, в порядке отправки."""
        return "\n".join(self.texts)


# Ключ — чат. У одного человека один черновик: он и пишет в один чат.
_drafts = {}


def add(chat_id, text="", files=(), homework_id=None):
    """Дописать присланное в черновик. Возвращает (черновик, сколько не влезло).

    Больше MAX_FILES файлов в одно сообщение всё равно не уйдёт — эту границу
    держит services.save_attachments, одну на сайт и на бота. Упираемся в неё
    здесь же, а не через две минуты при отправке: сказать «этот файл не влез»
    надо тому, кто его только что прислал, и сразу.
    """
    draft = _drafts.setdefault(chat_id, Draft())
    if text:
        draft.texts.append(text)
    # Домашку выбирают один раз, в начале. Второй выбор перекрывает первый,
    # а «просто вопрос» (None) уже накопленную привязку не сбрасывает.
    if homework_id is not None:
        draft.homework_id = homework_id

    files = list(files)
    # Свободных мест никогда не меньше нуля: выше этой границы список не растёт.
    room = files_module.MAX_FILES - len(draft.files)
    draft.files.extend(files[:room])
    return draft, len(files) - min(room, len(files))


def take(chat_id):
    """Забрать черновик и снять таймер. None — забирать нечего.

    Забирается он именно так, одним движением и без await: и кнопка, и таймер
    зовут это место, а уйти работа должна один раз.
    """
    draft = _drafts.pop(chat_id, None)
    if draft is not None and draft.timer is not None:
        try:
            draft.timer.cancel()
        except RuntimeError:
            # Цикл событий, в котором завели таймер, уже закрыт — отменять
            # нечего. В бою так не бывает: цикл один на весь процесс бота.
            pass
        draft.timer = None
    return draft


def peek(chat_id):
    """Есть ли что-то накопленное. Ничего не меняет."""
    return _drafts.get(chat_id)


def arm(chat_id, send, delay=None):
    """Перезавести таймер автоотправки: отсчёт идёт от последнего сообщения.

    `send` — корутинная функция без аргументов, которая и отправит накопленное.
    """
    draft = _drafts.get(chat_id)
    if draft is None:
        return
    if draft.timer is not None:
        draft.timer.cancel()
    draft.timer = asyncio.create_task(
        _wait_and_send(chat_id, send, AUTO_SEND_DELAY if delay is None else delay)
    )


async def _wait_and_send(chat_id, send, delay):
    # Ожидание снаружи try: отмену тут ловить нечем — она и означает, что
    # кнопку нажали или прислали ещё одно сообщение, и таймер больше не нужен.
    await asyncio.sleep(delay)

    draft = _drafts.get(chat_id)
    if draft is not None:
        # Отцепляем таймер от черновика до отправки. Иначе take() внутри send()
        # отменит ровно ту задачу, из которой его и позвали, и работа не уйдёт.
        draft.timer = None

    try:
        await send()
    except Exception:
        # Задача живёт сама по себе: её исключение никто не ждёт и не увидит.
        # Без этого лога автоотправка падала бы совершенно молча.
        logger.exception("Не удалась автоотправка накопленного")


def forget_all():
    """Забыть всё. Нужно тестам, чтобы черновик одного не достался другому."""
    for chat_id in list(_drafts):
        take(chat_id)
