"""Вся бизнес-логика проекта.

Вьюхи сайта и хендлеры бота только зовут функции отсюда и ничего не решают
сами — иначе логика разъедется между двумя интерфейсами.
"""

import logging
import shutil
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
# monotonic, а не time.now(): считаем длительность захода, и переводу часов
# на неё влиять не должно. Имя time в этом модуле уже занято datetime.time.
from pathlib import Path
from time import monotonic
from typing import NamedTuple
from urllib.parse import urljoin
from zoneinfo import ZoneInfo, available_timezones

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Case, F, Q, Sum, Value, When
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.crypto import get_random_string
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext_lazy as _

from core import notifications
from core.choices import (
    ActionKind,
    AuthorRole,
    AvailabilityMode,
    Currency,
    Duration,
    ExceptionType,
    LessonStatus,
    Mode,
    NotificationKind,
    NotificationStatus,
    RequestKind,
    RequestStatus,
    Role,
    Weekday,
)
from core.files import MAX_FILES, prepare_upload, validate_uploads
from core.locale import timezone_of
from core.models import (
    ActionAttempt,
    Attachment,
    Availability,
    AvailabilityException,
    BotDraft,
    Direction,
    Homework,
    Lead,
    Lesson,
    LessonSeries,
    LoginAttempt,
    Message,
    Notification,
    RescheduleRequest,
    Review,
    SiteSettings,
    StudentProfile,
    Subscription,
    TelegramLinkCode,
    Thread,
    User,
)

logger = logging.getLogger(__name__)


# Акцию закрываем по Москве: большинство учеников живёт по этому времени.
PROMO_TIMEZONE = ZoneInfo("Europe/Moscow")
PROMO_LAST_DAYS = 7


@dataclass(frozen=True)
class Promo:
    """Действующая акция: цена, последний день и день, когда вернётся обычная."""

    price: Decimal
    until: date
    after: date
    is_last_days: bool
    is_last_day: bool


@dataclass(frozen=True)
class Price:
    """Цена часа, какой её видит посетитель. regular — обычная, если идёт акция."""

    hour: Decimal
    currency: str
    regular: Decimal | None = None
    promo: Promo | None = None

    @property
    def saving(self):
        return self.regular - self.hour if self.promo else None


def current_promo(site=None):
    """Акция, если она идёт сейчас. Последний день действует целиком."""
    site = site or SiteSettings.load()
    if site.promo_price is None or site.promo_until is None:
        return None
    left = (site.promo_until - timezone.now().astimezone(PROMO_TIMEZONE).date()).days
    if left < 0:
        return None
    return Promo(
        price=site.promo_price,
        until=site.promo_until,
        after=site.promo_until + timedelta(days=1),
        is_last_days=left < PROMO_LAST_DAYS,
        is_last_day=left == 0,
    )


def lesson_price(direction=None, site=None):
    """Цена часа для направления, а без своей цены — общая. С учётом акции."""
    site = site or SiteSettings.load()
    if direction is not None and direction.price_hour is not None:
        hour, currency = direction.price_hour, Currency(direction.price_currency)
    else:
        hour, currency = site.price_hour_usd, Currency.USD
    promo = current_promo(site)
    if promo and currency == Currency.RUB and hour > promo.price:
        return Price(promo.price, str(currency.label), regular=hour, promo=promo)
    return Price(hour, str(currency.label))


def common_price(site=None):
    """Одна цена на все страницы. None — у направлений они разные."""
    site = site or SiteSettings.load()
    pages = Direction.objects.exclude(slug=None)
    prices = {lesson_price(direction, site) for direction in pages}
    if not prices:
        return lesson_price(site=site)
    return prices.pop() if len(prices) == 1 else None


@transaction.atomic
def create_lead(ip="", **fields):
    """Принять заявку с сайта: сохранить и позвать репетитора.

    Оба отказа — ValidationError, вьюха покажет их над формой.

    Набор закрыт — заявку не берём. Шаблон форму в этом случае прячет, но
    спрятанная кнопка защитой не считается (§13 ТЗ): POST по адресу отправит
    кто угодно.

    Частота — по адресу посетителя. Без неё скрипт кладёт в базу сколько
    угодно заявок, и каждая уходит репетитору отдельным уведомлением.

    Возвращает сохранённый Lead.
    """
    if not SiteSettings.load().is_accepting_students:
        raise ValidationError(
            _("Сейчас набор закрыт. Напишите напрямую — подскажу, когда откроется."),
            code="not_accepting",
        )
    check_action_limit(
        ActionKind.LEAD,
        ip or "неизвестный адрес",
        _("Заявка уже отправлена, я её вижу. Если это срочно — напишите в мессенджер."),
    )
    lead = Lead.objects.create(**fields)
    notify_tutor_about_lead(lead)
    return lead


def _promised_price(lead):
    """Цена по акции, которую человек видел, когда оставлял заявку, или None."""
    price = lesson_price(lead.direction) if lead.direction else common_price()
    return price if price and price.promo else None


def notify_tutor_about_lead(lead):
    """Положить в очередь уведомление репетитору о новой заявке (§10 ТЗ)."""
    tutor = get_tutor()
    if tutor is None:
        logger.warning("Заявка #%s: репетитора в базе нет, некому сообщить", lead.pk)
        return None
    return enqueue(
        tutor,
        NotificationKind.NEW_LEAD,
        f"lead:{lead.pk}",
        notifications.new_lead(tutor, lead, _promised_price(lead)),
    )


# --- Аккаунты: пароли и часовой пояс. §3 и §13 ТЗ ---------------------------

# Без похожих друг на друга символов: пароль репетитор диктует или пересылает
# в мессенджере, и «l» вместо «1» стоит потерянного вечера.
PASSWORD_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PASSWORD_LENGTH = 12


def generate_password():
    """Случайный пароль для выдачи ученику."""
    return get_random_string(PASSWORD_LENGTH, PASSWORD_ALPHABET)


def issue_password(user):
    """Выдать пользователю новый пароль и потребовать сменить его при входе.

    Возвращает пароль открытым текстом — единственный момент, когда его вообще
    можно увидеть. В базе лежит только хеш, показать пароль повторно нельзя.
    Старый пароль и все открытые входы перестают действовать сразу.
    """
    raw_password = generate_password()
    user.set_password(raw_password)
    user.must_change_password = True
    user.save()
    # Чат тоже отвязываем: бот по /password присылает ссылку на смену пароля, и
    # с чужим привязанным чатом новый пароль ничего бы не защитил.
    TelegramLinkCode.objects.filter(user=user, used_at__isnull=True).delete()
    if unlink_telegram(user):
        _show_in_cabinet(
            user,
            NotificationKind.TELEGRAM_LOST,
            notifications.telegram_unlinked_with_password(user),
        )
    # Забывший пароль обычно уже запер себе вход попытками вспомнить.
    reset_login_attempts(user.email)
    return raw_password


def password_reset_url(user):
    """Одноразовая ссылка на новый пароль. Её присылает бот в привязанный чат.

    Сам пароль в чат не шлём: переписка хранится годами, а ссылка умирает через
    PASSWORD_RESET_TIMEOUT или сразу после смены пароля.
    """
    path = _cabinet_link(
        user,
        "password_reset_confirm",
        urlsafe_base64_encode(force_bytes(user.pk)),
        default_token_generator.make_token(user),
    )
    return urljoin(settings.SITE_URL, path)


def finish_password_reset(user):
    """Пароль придуман по ссылке из бота: снять требование и замок входа."""
    mark_password_changed(user)
    reset_login_attempts(user.email)


def ensure_student_profile(user):
    """Завести ученику профиль, если его ещё нет. Возвращает профиль или None.

    Профиль — не необязательное дополнение: в нём ссылка на созвон, формат
    занятий по умолчанию и класс, то есть половина карточки урока. Раньше он
    создавался только руками через инлайн в админке, а инлайн на форме
    создания не показывается вовсе — и у живых учеников профиля не было.
    Поэтому заводим его сами, на каждое сохранение пользователя-ученика.

    Дёргать можно сколько угодно раз: get_or_create ничего не продублирует и
    уже заполненный профиль не перезапишет.
    """
    if user.role != Role.STUDENT:
        return None
    profile, _created = StudentProfile.objects.get_or_create(user=user)
    return profile


def mark_password_changed(user):
    """Снять требование сменить пароль. Зовётся после успешной смены."""
    if user.must_change_password:
        user.must_change_password = False
        user.save(update_fields=["must_change_password"])


def remember_timezone(user, tz_name):
    """Запомнить пояс, определённый браузером при первом входе.

    Второй раз не срабатывает: дальше пояс меняется только руками в профиле,
    иначе поездка в отпуск переписала бы расписание ученика.
    Возвращает True, если пояс записан.
    """
    if user.timezone_detected:
        return False
    if tz_name not in available_timezones():
        logger.warning("Браузер прислал неизвестный пояс %r", tz_name)
        return False
    user.timezone = tz_name
    user.timezone_detected = True
    user.save(update_fields=["timezone", "timezone_detected"])
    return True


# --- Привязка Telegram. §3 ТЗ -----------------------------------------------

# Код одноразовый, живёт пятнадцать минут, а неверных попыток с одного чата
# немного (ACTION_LIMITS). Восемь знаков — чтобы подобрать не вышло и с тысячи
# чатов сразу: вариантов около триллиона.
TELEGRAM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
TELEGRAM_CODE_LENGTH = 8
TELEGRAM_CODE_TTL = timedelta(minutes=15)


@transaction.atomic
def issue_telegram_code(user):
    """Выдать одноразовый код привязки. Старые невыданные коды гасим.

    Иначе у ученика на руках оказывается несколько живых кодов сразу, и он
    присылает боту тот, который нашёл первым. Возвращает TelegramLinkCode.
    """
    TelegramLinkCode.objects.filter(user=user, used_at__isnull=True).update(
        used_at=timezone.now()
    )
    return TelegramLinkCode.objects.create(
        user=user,
        code=get_random_string(TELEGRAM_CODE_LENGTH, TELEGRAM_CODE_ALPHABET),
        expires_at=timezone.now() + TELEGRAM_CODE_TTL,
    )


def request_telegram_code(user, password):
    """Код привязки из кабинета — только вместе с паролем.

    Привязанный чат умеет сменить пароль. Без этой проверки минуты у чужого
    открытого кабинета хватало, чтобы забрать его насовсем.
    """
    if is_action_throttled(ActionKind.PASSWORD_CHECK, user.pk):
        raise ValidationError(
            _("Слишком много неверных паролей. Попробуйте через 15 минут."),
            code="too_often",
        )
    if not user.check_password(password or ""):
        register_action(ActionKind.PASSWORD_CHECK, user.pk)
        raise ValidationError(_("Пароль не подошёл."), code="wrong_password")
    return issue_telegram_code(user)


class TelegramLinkError(Exception):
    """Код не подошёл. В тексте — что именно сказать человеку."""


def link_telegram(code, telegram_id, telegram_username=""):
    """Привязать чат к пользователю по коду из кабинета. Возвращает User.

    Не подошёл код — TelegramLinkError с готовым текстом: бот его просто
    пересылает, решать за него тут нечего.
    """
    if is_action_throttled(ActionKind.TELEGRAM_CODE, telegram_id):
        raise TelegramLinkError(
            _("Слишком много неверных кодов. Попробуйте через 15 минут.")
        )
    try:
        return _link_by_code(code, telegram_id, telegram_username)
    except TelegramLinkError:
        # Отметка — вне транзакции привязки: отказ её откатывает, и вместе с
        # ней пропала бы и попытка.
        register_action(ActionKind.TELEGRAM_CODE, telegram_id)
        raise


@transaction.atomic
def _link_by_code(code, telegram_id, telegram_username):
    code = (code or "").strip().upper()
    link = (
        TelegramLinkCode.objects.select_for_update()
        .filter(code=code, used_at__isnull=True, expires_at__gt=timezone.now())
        .select_related("user")
        .first()
    )
    if link is None:
        raise TelegramLinkError(
            _("Код не подошёл. Возьмите новый в кабинете — он живёт 15 минут.")
        )

    # Один и тот же чат не может быть двумя учениками сразу. Отвязываем
    # прежнего владельца молча: обычно это тот же человек с новым аккаунтом.
    User.objects.filter(telegram_id=telegram_id).exclude(pk=link.user_id).update(
        telegram_id=None, telegram_username=""
    )

    user = link.user
    user.telegram_id = telegram_id
    user.telegram_username = (telegram_username or "")[:64]
    user.save(update_fields=["telegram_id", "telegram_username"])

    link.used_at = timezone.now()
    link.save(update_fields=["used_at"])
    # В кабинете, а не в чате: новый чат и так об этом знает.
    _show_in_cabinet(
        user, NotificationKind.TELEGRAM_LINKED, notifications.telegram_linked(user)
    )
    return user


def unlink_telegram(user):
    """Отвязать Telegram. Уведомления после этого приходят только в кабинет."""
    if user.telegram_id is None:
        return False
    user.telegram_id = None
    user.telegram_username = ""
    user.save(update_fields=["telegram_id", "telegram_username"])
    return True


def get_student(pk):
    """Ученик по номеру. None — такого нет, он в архиве или это не ученик.

    Нужна боту: в реплае репетитора ученик приходит номером из пометки.
    """
    return User.objects.filter(pk=pk, role=Role.STUDENT, is_archived=False).first()


def user_by_telegram_id(telegram_id):
    """Кто это пишет боту. None — значит, чат ещё не привязан.

    Архивных не пускаем: у них кабинет закрыт, и бот тоже.
    """
    return User.objects.filter(telegram_id=telegram_id, is_archived=False).first()


# --- Архив вместо удаления. §13 ТЗ -------------------------------------------


@transaction.atomic
def archive_student(student, now=None):
    """Закончили заниматься: закрыть кабинет и бота, освободить расписание.

    История остаётся: прошедшие уроки, домашки, лента, отзывы. Возвращает
    False, если архивировать нечего: это не ученик или он уже в архиве.
    Репетитора в архив нельзя: он остался бы без входа в собственный сайт.
    """
    if student.role != Role.STUDENT or student.is_archived:
        return False
    now = now or timezone.now()

    # Сначала Telegram: про всё, что ниже, писать человеку в чат уже незачем.
    unlink_telegram(student)
    TelegramLinkCode.objects.filter(user=student, used_at__isnull=True).delete()
    BotDraft.objects.filter(student=student).delete()

    for series in student_series(student):
        stop_series(series, now=now)
    # Разовые и перенесённые уроки в сериях не числятся, их отменяем сами.
    for lesson in upcoming_lessons(student, now=now):
        cancel_lesson(lesson, by=Role.TUTOR)
    # Без этого слот, который он просил, держался бы ещё двое суток.
    RescheduleRequest.objects.filter(
        lesson__student=student, status=RequestStatus.PENDING
    ).update(status=RequestStatus.REJECTED, resolved_at=now)
    # Вернётся через год — старые «расписание изменилось» его встречать не должны.
    Notification.objects.filter(user=student, seen_at__isnull=True).update(seen_at=now)

    student.is_archived = True
    student.save(update_fields=["is_archived"])
    return True


def restore_student(student):
    """Вернуть из архива: снова открыть кабинет и вход по прежнему паролю.

    Серии и уроки не возвращаются: время могли занять другие, договариваться
    надо заново. Telegram ученик тоже привязывает снова.
    """
    if not student.is_archived:
        return False
    student.is_archived = False
    student.save(update_fields=["is_archived"])
    return True


# --- Ограничение частоты входа. §13 ТЗ --------------------------------------

# Считаем в два счётчика сразу, потому что обойти можно каждый по отдельности.
#
# По адресу — пять неудач за пятнадцать минут. Ловит обычный перебор с одной
# машины, но бессилен против перебора с меняющихся адресов.
#
# По логину — десять неудач за то же окно, с любых адресов. Ловит как раз
# распределённый перебор. Порог выше не случайно: этим счётчиком чужой человек
# может запереть вход ученику, просто вводя его email с неверным паролем.
# Замок снимается сам через пятнадцать минут, а успешный вход снимает его
# сразу — поэтому запереть надолго не выйдет.
#
# Знакомое устройство (core/devices.py) считаем отдельно, и чужие неудачи его не
# касаются. Иначе любой, кто знает почту репетитора, держал бы его за дверью.
# Свой счётчик у устройства остаётся: перебирать пароль нельзя и с него.
#
# Числа держим здесь, а не в настройках: это правило, а не конфигурация.
LOGIN_ATTEMPT_LIMIT = 5
LOGIN_EMAIL_ATTEMPT_LIMIT = 10
LOGIN_ATTEMPT_WINDOW = timedelta(minutes=15)


def normalize_login(email):
    """Привести введённый логин к тому виду, в котором мы его считаем.

    Без этого счётчик обходится сменой регистра: «Anna@…» и «anna@…» стали бы
    двумя разными адресами, а вход это один и тот же аккаунт.
    """
    return (email or "").strip().lower()[:254]


def _attempts_within_window(**lookups):
    """Попытки внутри окна, свежие последними."""
    since = timezone.now() - LOGIN_ATTEMPT_WINDOW
    return LoginAttempt.objects.filter(created_at__gte=since, **lookups)


def failed_login_count(ip):
    """Сколько неудач с этого адреса внутри окна."""
    return _attempts_within_window(ip=ip).count()


def failed_email_count(email):
    """Сколько неудач по этому логину внутри окна, со всех адресов сразу."""
    email = normalize_login(email)
    return _attempts_within_window(email=email).count() if email else 0


def is_login_blocked(ip, email="", device=""):
    """Заперт ли вход — хоть по адресу, хоть по логину.

    `device` — ключ знакомого устройства, у него только свой счётчик.
    """
    if device:
        return is_action_throttled(ActionKind.LOGIN_DEVICE, device)
    if failed_login_count(ip) >= LOGIN_ATTEMPT_LIMIT:
        return True
    return failed_email_count(email) >= LOGIN_EMAIL_ATTEMPT_LIMIT


def login_block_seconds_left(ip, email="", device=""):
    """Через сколько секунд можно будет попробовать снова.

    Отсчёт идёт от самой старой попытки внутри окна: как только она выпадет
    из пятнадцати минут, счётчик станет меньше порога и замок откроется сам.
    Замков может быть два сразу — ждать придётся дольший из них.
    """
    if device:
        return _seconds_left(
            ActionAttempt.objects.filter(
                kind=ActionKind.LOGIN_DEVICE,
                key=device,
                created_at__gte=timezone.now() - LOGIN_ATTEMPT_WINDOW,
            )
        )
    waits = [0]
    if failed_login_count(ip) >= LOGIN_ATTEMPT_LIMIT:
        waits.append(_seconds_until_oldest_expires(ip=ip))
    email = normalize_login(email)
    if email and failed_email_count(email) >= LOGIN_EMAIL_ATTEMPT_LIMIT:
        waits.append(_seconds_until_oldest_expires(email=email))
    return max(waits)


def _seconds_until_oldest_expires(**lookups):
    return _seconds_left(_attempts_within_window(**lookups))


def _seconds_left(attempts):
    oldest = attempts.order_by("created_at").first()
    if oldest is None:
        return 0
    left = (oldest.created_at + LOGIN_ATTEMPT_WINDOW) - timezone.now()
    return max(0, int(left.total_seconds()))


def register_failed_login(ip, email="", device=""):
    """Записать неудачную попытку.

    Попытки, которые уже отбиты замком, не записываем: иначе тот, кто долбится
    в дверь, продлевал бы себе блокировку бесконечно, а нам нужно, чтобы через
    пятнадцать минут тишины она снялась сама.
    """
    if is_login_blocked(ip, email, device):
        return None
    if device:
        return register_action(ActionKind.LOGIN_DEVICE, device)
    return LoginAttempt.objects.create(ip=ip, email=normalize_login(email))


def reset_login_attempts(email):
    """Успешный вход стирает попытки по своему логину — и только по нему.

    Раньше стирались все попытки с адреса. Из-за этого любой ученик со своим
    рабочим паролем обнулял чужой перебор: четыре попытки по чужому логину,
    один свой вход — и счётчик снова нулевой. Чужие попытки теперь остаются,
    и адрес запирается на пятой, как и задумано.
    """
    email = normalize_login(email)
    if not email:
        return 0
    deleted, _details = LoginAttempt.objects.filter(email=email).delete()
    user_id = user_id_by_login(email)
    if user_id is not None:
        ActionAttempt.objects.filter(
            kind=ActionKind.LOGIN_DEVICE, key__startswith=f"{user_id}:"
        ).delete()
    return deleted


def user_id_by_login(email):
    """Номер пользователя по тому, что ввели в форму входа. None — нет такого."""
    return (
        User.objects.filter(email__iexact=normalize_login(email))
        .values_list("pk", flat=True)
        .first()
    )


# --- Ограничение частоты остального. §13 ТЗ ----------------------------------

# Сколько раз и за какое время. Пороги с запасом: живой человек в них не
# упирается, а скрипт упирается сразу.
#
# Заявка — по адресу посетителя: форма публичная, других имён у нас нет.
# Отзыв и сообщение — по номеру ученика: аккаунт уже есть, и считать по нему
# честнее, чем по адресу, который меняется вместе с вайфаем.
ACTION_LIMITS = {
    ActionKind.LEAD: (3, timedelta(hours=1)),
    ActionKind.REVIEW: (3, timedelta(days=1)),
    ActionKind.MESSAGE: (20, timedelta(hours=1)),
    ActionKind.TELEGRAM_CODE: (5, timedelta(minutes=15)),
    ActionKind.PASSWORD_CHECK: (5, timedelta(minutes=15)),
    ActionKind.LOGIN_DEVICE: (LOGIN_ATTEMPT_LIMIT, LOGIN_ATTEMPT_WINDOW),
    # Каждая отмена и каждый запрос будят репетитора. Двадцати в сутки хватает,
    # чтобы отменить месяц занятий перед каникулами.
    ActionKind.LESSON_CHANGE: (20, timedelta(days=1)),
    # Считаем присланные файлы, а не принятые: испорченная картинка занимает
    # сервер так же, как хорошая.
    ActionKind.UPLOAD: (60, timedelta(hours=1)),
}

# Сколько знаков берём в одном сообщении. Без предела два миллиона букв
# превращали чат репетитора в страницу на десятки мегабайт.
MAX_MESSAGE_LENGTH = 10_000
MAX_COMMENT_LENGTH = 4_000


def action_count(kind, key):
    """Сколько раз это уже делали внутри окна."""
    _limit, window = ACTION_LIMITS[kind]
    return ActionAttempt.objects.filter(
        kind=kind, key=str(key), created_at__gte=timezone.now() - window
    ).count()


def is_action_throttled(kind, key):
    limit, _window = ACTION_LIMITS[kind]
    return action_count(kind, key) >= limit


def register_action(kind, key):
    """Отметить, что действие произошло. Отсюда и считается лимит."""
    return ActionAttempt.objects.create(kind=kind, key=str(key))


def check_action_limit(kind, key, message):
    """Пропустить действие или отказать. Отказ — ValidationError с текстом.

    Отметку ставим только когда пропустили: иначе тот, кто упёрся в лимит,
    продлевал бы его себе бесконечно, и окно никогда бы не закрылось.
    """
    if is_action_throttled(kind, key):
        raise ValidationError(message, code="too_often")
    register_action(kind, key)


def purge_action_attempts(older_than):
    """Удалить старые отметки. Зовётся той же командой, что чистит входы."""
    deleted, _details = ActionAttempt.objects.filter(
        created_at__lt=timezone.now() - older_than
    ).delete()
    return deleted


def purge_login_attempts(older_than):
    """Удалить попытки старше указанного срока. Зовётся командой по крону.

    Возвращает количество удалённых записей.
    """
    deleted, _details = LoginAttempt.objects.filter(
        created_at__lt=timezone.now() - older_than
    ).delete()
    return deleted


# --- Язык интерфейса --------------------------------------------------------


def is_supported_language(language):
    return any(code == language for code, _name in settings.LANGUAGES)


def set_language(user, language):
    """Запомнить выбранный язык в профиле.

    Единственное место, где меняется User.language: и переключатель в шапке,
    и поле в профиле зовут эту функцию. Возвращает True, если язык записан.
    """
    if not is_supported_language(language):
        return False
    if user.language != language:
        user.language = language
        user.save(update_fields=["language"])
    return True


# --- Расписание: генерация уроков и свободные слоты. §5 ТЗ -------------------

# Правила, а не настройки: меняются вместе с ТЗ, а не в .env.
SCHEDULE_HORIZON = timedelta(weeks=4)  # на сколько вперёд достраиваем уроки
# Горизонт выбора слота при переносе. Короче, чем горизонт расписания: на
# четыре недели вперёд свободного времени набираются сотни строк, и выбрать
# из них нельзя ничего. Через две недели — это всё ещё «скоро».
RESCHEDULE_HORIZON = timedelta(weeks=2)
SLOT_STEP = timedelta(minutes=30)  # шаг нарезки свободных слотов
MIN_LEAD_TIME = timedelta(hours=24)  # ближе этого срока записаться нельзя
HOLD_TIME = timedelta(hours=48)  # столько держим слот под запросом на перенос

UTC = ZoneInfo("UTC")


def get_tutor():
    """Репетитор: кому уходят уведомления и в чьём поясе заданы окна.

    Порядок такой:

    1. Явная ссылка в настройках сайта — она главнее всего.
    2. Поле пустое, а репетитор в базе ровно один — берём его. Это обычный
       случай для проекта из одного человека, настраивать там нечего.
    3. Поле пустое, а репетиторов несколько — выбирать за хозяина сайта
       нельзя. Раньше здесь стоял ``order_by("pk").first()``, и он молча
       выбирал самого старого по pk: после ``seed_demo`` им оказывался
       демо-аккаунт без ``telegram_id``, и все уведомления репетитору
       оседали в очереди со статусом «в кабинете». Теперь это громкая
       ошибка в лог, а на выходе None — событие не потеряется в очереди,
       но и не уедет молча не тому человеку.
    """
    # Читаем только id и не через load(): та создаёт строку настроек, а
    # get_tutor зовут из чтения, в том числе из шаблонов лендинга.
    chosen = (
        SiteSettings.objects.filter(pk=1).values_list("tutor", flat=True).first()
    )
    if chosen is not None:
        return User.objects.filter(pk=chosen).first()

    tutors = list(User.objects.filter(role=Role.TUTOR).order_by("pk")[:2])
    if len(tutors) == 1:
        return tutors[0]
    if not tutors:
        logger.error(
            "В базе нет ни одного пользователя с ролью «репетитор»: "
            "уведомления отправлять некому."
        )
        return None

    logger.error(
        "Репетиторов в базе несколько, а в настройках сайта не указано, "
        "кто из них хозяин. Заполните поле «Репетитор» в «Настройки сайта» — "
        "до тех пор уведомления репетитору отправлять некому."
    )
    return None


def tutor_timezone():
    """Пояс, в котором заданы окна доступности.

    Своего поля пояса у Availability нет, и это не упущение: окно — это
    «когда я готов работать», то есть время репетитора. У серии занятий,
    наоборот, время местное для ученика — так и написано в модели. Два этих
    времени путать нельзя, поэтому и там, и там перевод идёт через
    local_to_utc с явно указанным поясом.

    Если репетитор не определился, откатываемся на пояс проекта, но с
    жалобой в лог: тихий откат здесь сдвинул бы все окна разом, и заметить
    это можно было бы только по разъехавшемуся расписанию.
    """
    tutor = get_tutor()
    if tutor is None:
        logger.error(
            "Пояс окон доступности не от кого взять, считаем их в %s. "
            "Проверьте поле «Репетитор» в настройках сайта.",
            settings.TIME_ZONE,
        )
        return settings.TIME_ZONE
    return tutor.timezone


def local_to_utc(day, time_local, tz_name):
    """Дата плюс местное время — в момент по UTC.

    Единственное место в проекте, где делается этот перевод: «17:00» без
    указания, чьё оно, — источник самых неприятных багов в расписании (§15 ТЗ).
    """
    return datetime.combine(day, time_local, tzinfo=ZoneInfo(tz_name)).astimezone(UTC)


def _days_between(date_from, date_to):
    """Все даты диапазона, включая обе границы."""
    day = date_from
    while day <= date_to:
        yield day
        day += timedelta(days=1)


# --- Генерация уроков по сериям ---------------------------------------------


def _series_schedule(series, now, horizon, from_date=None):
    """Каким расписание серии должно быть: {дата по серии: начало в UTC}.

    Дата местная для ученика: он занимается во вторник вечером, даже если по
    UTC это уже среда. Ключ именно такой, потому что уникальное ограничение
    в базе стоит на паре (серия, дата).
    """
    student_tz = series.student.timezone
    today = now.astimezone(ZoneInfo(student_tz)).date()

    start = max(today, series.active_from)
    if from_date is not None:
        start = max(start, from_date)
    end = today + horizon
    if series.active_until is not None:
        end = min(end, series.active_until)

    # Выходные репетитора берём с запасом в сутки: при разнице поясов его дата
    # и дата ученика могут не совпадать.
    closed = _closed_dates(start - timedelta(days=1), end + timedelta(days=1))
    tutor_tz = ZoneInfo(tutor_timezone())

    schedule = {}
    for day in _days_between(start, end):
        if day.weekday() != series.weekday:
            continue
        starts_at = local_to_utc(day, series.time_local, student_tz)
        if starts_at <= now:
            continue  # задним числом уроки не выдумываем
        # «Не работаю» — это выходной репетитора, поэтому сверяем с его датой.
        if starts_at.astimezone(tutor_tz).date() in closed:
            continue
        schedule[day] = starts_at
    return schedule


def _closed_dates(date_from, date_to):
    return set(
        AvailabilityException.objects.filter(
            type=ExceptionType.CLOSED, date__gte=date_from, date__lte=date_to
        ).values_list("date", flat=True)
    )


def _create_missing_lessons(series, schedule):
    """Создать уроки на даты серии, которых ещё нет. Возвращает сами уроки.

    Не количество, а список: репетитору после правки серии показывается, какие
    именно уроки построились, а не сколько их (§16 ТЗ).
    """
    # Сверяемся по series_date, а не по времени начала. Именно поэтому
    # отменённый или перенесённый урок не воскресает: день уже отработан,
    # какой бы у урока ни стал статус и время.
    existing = set(series.lessons.values_list("series_date", flat=True))
    created = []
    for day, starts_at in sorted(schedule.items()):
        if day in existing:
            continue
        # create() в цикле, а не bulk_create(): тот пишет в базу мимо save(),
        # а вместе с ним и мимо проверки наивного времени. Уроков тут единицы.
        created.append(
            Lesson.objects.create(
                student=series.student,
                series=series,
                series_date=day,
                starts_at_utc=starts_at,
                duration_minutes=series.duration_minutes,
                mode=series.mode,
            )
        )
    return created


@transaction.atomic
def extend_schedule(weeks=None, now=None):
    """Достроить уроки по всем активным сериям на четыре недели вперёд.

    Ночная задача, `manage.py extend_schedule`. Запускать можно сколько угодно
    раз подряд: повторный запуск не создаёт ничего.
    Возвращает количество созданных уроков.
    """
    now = now or timezone.now()
    horizon = SCHEDULE_HORIZON if weeks is None else timedelta(weeks=weeks)
    created = []
    for series in LessonSeries.objects.filter(
        is_active=True, student__is_archived=False
    ).select_related("student"):
        created += _create_missing_lessons(
            series, _series_schedule(series, now, horizon)
        )
    # Только про новые уроки: о старых наложениях уже говорили прошлой ночью.
    built = {lesson.pk for lesson in created}
    notify_about_overlaps(
        [
            pair
            for pair in overlapping_lessons(now)
            if pair[0].pk in built or pair[1].pk in built
        ]
    )
    return len(created)


# --- Наложения уроков ---------------------------------------------------------


class SeriesOverlap(ValidationError):
    """Серия встаёт поверх чужих уроков. Можно, но только если так и задумано."""


def overlapping_lessons(now=None):
    """Будущие уроки, которые стоят на одно время. Пары, по времени начала.

    Разовый урок на занятое время не поставить, а серия может: её уроки
    строятся на месяц вперёд. Ещё серии разъезжаются сами, когда в стране
    ученика переводят часы, а у репетитора — нет (§15 ТЗ).
    """
    now = now or timezone.now()
    lessons = (
        Lesson.objects.filter(status=LessonStatus.PLANNED, starts_at_utc__gt=now)
        .select_related("student")
        .order_by("starts_at_utc", "pk")
    )
    pairs = []
    running = []  # уроки, которые к началу следующего ещё не закончились
    for lesson in lessons:
        running = [item for item in running if item.ends_at_utc > lesson.starts_at_utc]
        pairs += [(item, lesson) for item in running]
        running.append(lesson)
    return pairs


def series_overlaps(series, now=None):
    """Чужие уроки, на которые попала серия."""
    others = []
    for first, second in overlapping_lessons(now):
        if first.series_id == series.pk and second.series_id != series.pk:
            others.append(second)
        elif second.series_id == series.pk and first.series_id != series.pk:
            others.append(first)
    return others


def _refuse_overlap(series, now=None):
    others = series_overlaps(series, now)
    if others:
        raise SeriesOverlap(
            notifications.series_overlap(get_tutor() or series.student, others)
        )


def notify_about_overlaps(pairs):
    """Репетитору: два урока на одно время. Сам он это заметил бы в день урока."""
    tutor = get_tutor()
    if tutor is None or not pairs:
        return None
    first, second = pairs[0]
    return enqueue(
        tutor,
        NotificationKind.SCHEDULE_OVERLAP,
        f"overlap:{first.pk}:{second.pk}",
        notifications.schedule_overlap(tutor, pairs),
    )


class SeriesChange(NamedTuple):
    """Что сделала пересборка серии.

    Три числа — для сообщений в админке, три списка моментов по UTC — для
    кабинета репетитора: там после правки показывается, какие именно уроки
    построились, какие переехали и какие исчезли, как в разделе расписания
    показывается разница по слотам (§16 ТЗ).
    """

    created: int
    updated: int
    deleted: int
    appeared: tuple = ()
    moved: tuple = ()  # пары (было, стало)
    gone: tuple = ()

    def __bool__(self):
        return bool(self.appeared or self.moved or self.gone)


@transaction.atomic
def apply_series_change(series, from_date=None, now=None, weeks=None):
    """Пересобрать будущие уроки серии после её изменения.

    Действует с `from_date` вперёд, по умолчанию — с сегодняшнего дня ученика.
    Прошедшие уроки и всё, что не `planned` (проведённое, отменённое,
    перенесённое вручную), не трогаются ни при каких условиях: это история.

    Дата осталась в новом расписании — урок правится на месте. Даты больше
    нет — сменился день недели, серию выключили, день закрыли исключением —
    урок уходит из расписания, а его домашка остаётся: см. _drop_series_lesson.
    """
    now = now or timezone.now()
    horizon = SCHEDULE_HORIZON if weeks is None else timedelta(weeks=weeks)
    if from_date is None:
        from_date = now.astimezone(ZoneInfo(series.student.timezone)).date()

    schedule = (
        _series_schedule(series, now, horizon, from_date=from_date)
        if series.is_active
        else {}
    )

    updated = 0
    moved = []
    dropped = []
    planned = list(
        series.lessons.filter(
            status=LessonStatus.PLANNED,
            series_date__gte=from_date,
            starts_at_utc__gt=now,
        )
    )
    for lesson in planned:
        starts_at = schedule.get(lesson.series_date)
        if starts_at is None:
            dropped.append(lesson)
            continue
        if (
            lesson.starts_at_utc != starts_at
            or lesson.duration_minutes != series.duration_minutes
            or lesson.mode != series.mode
        ):
            # Переездом считаем только смену времени. Урок на месте, у
            # которого поменялась длительность или формат, тоже правится, но
            # показывать «переехал с 17:00 на 17:00» незачем.
            if lesson.starts_at_utc != starts_at:
                moved.append((lesson.starts_at_utc, starts_at))
            lesson.starts_at_utc = starts_at
            lesson.duration_minutes = series.duration_minutes
            lesson.mode = series.mode
            lesson.save(update_fields=["starts_at_utc", "duration_minutes", "mode"])
            updated += 1

    created = _create_missing_lessons(series, schedule)

    # Убираем лишнее после того, как построили новое: домашке со старого урока
    # нужно, куда переехать. Моменты запоминаем до удаления строк.
    gone = [lesson.starts_at_utc for lesson in dropped]
    replacements = {
        _week_of(lesson.series_date): lesson
        for lesson in series.lessons.filter(
            status=LessonStatus.PLANNED, series_date__in=list(schedule)
        )
    }
    for lesson in dropped:
        _drop_series_lesson(lesson, replacements.get(_week_of(lesson.series_date)))

    change = SeriesChange(
        created=len(created),
        updated=updated,
        deleted=len(gone),
        appeared=tuple(lesson.starts_at_utc for lesson in created),
        moved=tuple(sorted(moved)),
        gone=tuple(sorted(gone)),
    )
    notify_about_series_change(series.student, change)
    return change


def _week_of(day):
    """Неделя даты: пара (год, номер недели), чтобы Новый год её не разорвал."""
    return day.isocalendar()[:2]


def _drop_series_lesson(lesson, replacement):
    """Убрать из расписания урок, которого в серии больше нет.

    Домашку вместе с уроком не удаляем: ученик её, возможно, уже сделал, а
    каскад унёс бы и текст, и файлы с условием, молча. Поэтому:

    - на той же неделе у серии есть другой урок (`replacement`) — домашка
      переезжает на него, старый урок удаляется;
    - переехать некуда — урок не удаляется, а отменяется, и домашка остаётся
      при нём. Отдельное «урок отменён» не шлём: про всю правку ученику уходит
      одно сообщение из notify_about_series_change.
    """
    if replacement is not None:
        lesson.homeworks.update(lesson=replacement)
    elif lesson.homeworks.exists():
        lesson.status = LessonStatus.CANCELLED
        lesson.cancelled_by = Role.TUTOR
        # Дату серии освобождаем. Иначе генерация сочла бы день отработанным,
        # и после возврата к прежнему дню недели урок на нём не появился бы.
        lesson.series_date = None
        lesson.save(update_fields=["status", "cancelled_by", "series_date"])
        _close_pending_requests(lesson)
        return
    lesson.delete()


def notify_about_series_change(student, change):
    """Ученику: расписание поехало. Одно уведомление на всю правку (§10 ТЗ).

    Зовётся из apply_series_change, то есть из единственного места, где
    расписание по серии пересобирается, — значит, и из кабинета, и из админки
    уходит ровно одно сообщение, сколько бы уроков ни сдвинулось. Отменять
    занятия, о которых договаривались, молча нельзя, но и письмо на каждое
    слать незачем.

    Ключ у уведомления свой на каждый вызов: это разовое событие, а не
    напоминание, которое очередь встретит ещё раз и должна узнать.
    """
    if not change:
        return None
    return enqueue(
        student,
        NotificationKind.SCHEDULE_CHANGED,
        f"series-changed:{student.pk}:{timezone.now().isoformat()}",
        notifications.schedule_changed(
            student,
            appeared=len(change.appeared),
            moved=len(change.moved),
            gone=len(change.gone),
        ),
        link=_cabinet_link(student, "schedule"),
    )


# --- Серии занятий глазами репетитора. §16 ТЗ ---------------------------------


def get_series(pk):
    """Серия по номеру. Нет такой — None."""
    return LessonSeries.objects.filter(pk=pk).select_related("student").first()


def student_series(student, active_only=True):
    """Серии ученика. По умолчанию только действующие."""
    rows = LessonSeries.objects.filter(student=student)
    if active_only:
        rows = rows.filter(is_active=True)
    return list(rows)


def _first_date_on_weekday(weekday, not_before):
    """Первая дата этого дня недели не раньше указанной. Сама дата подходит."""
    return not_before + timedelta(days=(weekday - not_before.weekday()) % 7)


@dataclass(frozen=True)
class SeriesWhen:
    """Когда идёт серия: день недели, время и дата первого урока.

    Одно и то же занятие в разных поясах — это разное «когда»: и время другое,
    и день недели может не совпасть. Поэтому ответ всегда тройка, а не просто
    время.
    """

    weekday: int
    time_local: time
    first_date: date


def series_when(student, weekday, time_tutor, not_before):
    """«Мой вторник в 17:00» — в день недели и время ученика.

    В базе серия живёт временем ученика (§3 ТЗ), а репетитор задаёт своё, и
    между ними нужен перевод. Перевод привязан к дате: «17:00» без даты
    ничего не значит, а у пояса репетитора бывает переход на летнее время
    (§15 ТЗ). Берём первый урок серии — дату этого дня недели не раньше
    `not_before` в календаре репетитора.

    Вместе со временем может уехать и день недели: поздний вечер понедельника
    в Мадриде — это уже вторник в Уфе.
    """
    first = _first_date_on_weekday(weekday, not_before)
    local = local_to_utc(first, time_tutor, tutor_timezone()).astimezone(
        ZoneInfo(student.timezone)
    )
    return SeriesWhen(
        weekday=local.weekday(), time_local=local.time(), first_date=local.date()
    )


def series_tutor_when(series, now=None):
    """Тот же вопрос наоборот: как серия выглядит в календаре репетитора.

    Нужно форме правки: репетитор видит своё время, а не время ученика.
    Привязываемся к ближайшему уроку серии, а не к её началу: оно могло быть
    давно, а нас интересует, как серия идёт сейчас.
    """
    now = now or timezone.now()
    today = now.astimezone(ZoneInfo(series.student.timezone)).date()
    anchor = _first_date_on_weekday(series.weekday, max(series.active_from, today))
    local = local_to_utc(anchor, series.time_local, series.student.timezone).astimezone(
        ZoneInfo(tutor_timezone())
    )
    return SeriesWhen(
        weekday=local.weekday(), time_local=local.time(), first_date=local.date()
    )


def _student_date(day, student):
    """Дата ученика, на которую приходится полночь репетитора этого дня.

    Границу «применить с этой даты» репетитор задаёт в своём календаре, а
    уроки помечены датой ученика. У ученика западнее полночь репетитора — это
    ещё вчерашний вечер, и без перевода вечерний урок остался бы нетронутым.
    """
    return (
        local_to_utc(day, time(0, 0), tutor_timezone())
        .astimezone(ZoneInfo(student.timezone))
        .date()
    )


@transaction.atomic
def create_series(
    student,
    weekday,
    time_tutor,
    duration_minutes,
    mode,
    active_from,
    now=None,
    allow_overlap=False,
):
    """Завести регулярную договорённость и сразу построить по ней уроки.

    Ждать ночного extend_schedule незачем: уроки строит тот же
    apply_series_change, что и при любой другой правке серии. Возвращает пару
    (серия, что стало с уроками).

    Попали на чужой урок — SeriesOverlap, и ничего не меняется. С
    `allow_overlap` серия встаёт всё равно: одно занятие из четырёх репетитор
    может захотеть подвинуть потом.
    """
    _lock_calendar()
    when = series_when(student, weekday, time_tutor, active_from)
    series = LessonSeries.objects.create(
        student=student,
        weekday=when.weekday,
        time_local=when.time_local,
        duration_minutes=duration_minutes,
        mode=mode,
        active_from=when.first_date,
        is_active=True,
    )
    change = apply_series_change(series, now=now)
    if not allow_overlap:
        _refuse_overlap(series, now)
    return series, change


@transaction.atomic
def update_series(
    series,
    weekday,
    time_tutor,
    duration_minutes,
    mode,
    from_date,
    now=None,
    allow_overlap=False,
):
    """Поменять день, время, длительность или формат серии с указанной даты.

    Дата — в календаре репетитора: правку задаёт он. Прошедшие уроки и всё,
    что не planned, apply_series_change не трогает ни при каких условиях, так
    что история не страдает (§5 ТЗ).

    «Действует с» при этом не сдвигается вперёд: серия шла и до правки, и
    уроки, которые она уже породила, остаются её уроками.

    Про чужие уроки и `allow_overlap` — то же, что в create_series.
    """
    _lock_calendar()
    when = series_when(series.student, weekday, time_tutor, from_date)
    series.weekday = when.weekday
    series.time_local = when.time_local
    series.duration_minutes = duration_minutes
    series.mode = mode
    series.active_from = min(series.active_from, when.first_date)
    series.save(
        update_fields=[
            "weekday",
            "time_local",
            "duration_minutes",
            "mode",
            "active_from",
        ]
    )
    change = apply_series_change(
        series, from_date=_student_date(from_date, series.student), now=now
    )
    if not allow_overlap:
        _refuse_overlap(series, now)
    return change


@transaction.atomic
def stop_series(series, now=None):
    """Остановить серию: ученик закончил заниматься.

    Будущие уроки серии исчезают из расписания — договорённости больше нет,
    и держать по ней занятия не за что. Прошедшие, проведённые и отменённые
    остаются: это история (§5 ТЗ). Урок, к которому задана домашка, остаётся
    отменённым — вместе с домашкой.

    Строку не удаляем, а выключаем: по ней видно, когда и как человек
    занимался, и на неё ссылаются прошедшие уроки.
    """
    now = now or timezone.now()
    series.is_active = False
    series.active_until = now.astimezone(ZoneInfo(series.student.timezone)).date()
    series.save(update_fields=["is_active", "active_until"])
    return apply_series_change(series, now=now)


# --- Свободные слоты ---------------------------------------------------------


@dataclass(frozen=True)
class FreeSlot:
    """Свободный слот в том виде, в каком его показывают ученику."""

    starts_at: datetime  # всегда в поясе ученика
    duration_minutes: int
    mode: str
    location: str

    @property
    def value(self):
        """Момент по UTC строкой: так слот опознают и форма, и кнопка бота.

        Показываем время в поясе ученика, а обратно принимаем UTC — иначе один
        и тот же момент выглядел бы разными строками у разных людей (§15 ТЗ).
        """
        return self.starts_at.astimezone(UTC).isoformat()


@dataclass(frozen=True)
class _Window:
    """Окно, куда можно поставить урок. Время местное для репетитора."""

    time_from: time
    time_to: time
    mode: str
    location: str
    buffer_before: timedelta
    buffer_after: timedelta
    # Откуда окно взялось: из шаблона недели или из разового исключения.
    # Нарезке слотов это безразлично, а календарю — нет: дополнительное окно
    # там отличается от обычного, иначе не видно, что день особенный (§16 ТЗ).
    is_extra: bool = False


def _windows_by_date(date_from, date_to):
    """Шаблон недели, разложенный по датам, с учётом исключений (шаг 1)."""
    template = {}
    for window in Availability.objects.all():
        template.setdefault(window.weekday, []).append(
            _Window(
                time_from=window.time_from,
                time_to=window.time_to,
                mode=window.mode,
                location=window.location,
                buffer_before=timedelta(minutes=window.buffer_before_minutes),
                buffer_after=timedelta(minutes=window.buffer_after_minutes),
            )
        )

    closed = set()
    extra = {}
    for exception in AvailabilityException.objects.filter(
        date__gte=date_from, date__lte=date_to
    ):
        if exception.type == ExceptionType.CLOSED:
            closed.add(exception.date)
        elif exception.time_from and exception.time_to:
            # Буферных полей у исключения в модели нет, поэтому здесь они
            # нулевые: дополнительное окно открывают руками под конкретный случай.
            extra.setdefault(exception.date, []).append(
                _Window(
                    time_from=exception.time_from,
                    time_to=exception.time_to,
                    mode=exception.mode,
                    location=exception.location,
                    buffer_before=timedelta(),
                    buffer_after=timedelta(),
                    is_extra=True,
                )
            )

    by_date = {}
    for day in _days_between(date_from, date_to):
        if day in closed:
            continue  # «не работаю» закрывает день целиком
        windows = template.get(day.weekday(), []) + extra.get(day, [])
        if windows:
            by_date[day] = windows
    return by_date


def _busy_intervals(
    date_from,
    date_to,
    now,
    exclude_lesson=None,
    exclude_request=None,
    ignore_holds=False,
):
    """Занятое время в UTC: уроки всех учеников и удержания слотов (шаги 4–5).

    `exclude_lesson` и `exclude_request` нужны переносу: урок, который как раз
    переезжает, и запрос, ради которого слот и держится, не должны загораживать
    место сами себе.

    `ignore_holds` — для решения репетитора: удержание прячет слот от учеников,
    но самому репетитору оно не указ. Он решает, кому это время достанется,
    и мешает ему только настоящий урок.
    """
    # Границы с запасом в сутки: урок мог начаться в предыдущие сутки по UTC
    # и тянуться в наши.
    since = datetime.combine(date_from, time.min, tzinfo=UTC) - timedelta(days=1)
    until = datetime.combine(date_to, time.max, tzinfo=UTC) + timedelta(days=1)

    lessons = Lesson.objects.filter(
        status=LessonStatus.PLANNED,
        starts_at_utc__gte=since,
        starts_at_utc__lte=until,
    )
    if exclude_lesson is not None:
        lessons = lessons.exclude(pk=exclude_lesson.pk)
    intervals = [(lesson.starts_at_utc, lesson.ends_at_utc) for lesson in lessons]

    if ignore_holds:
        return intervals

    # Слот, который держит чужой запрос на перенос, занят, пока не решён.
    holds = RescheduleRequest.objects.filter(
        status=RequestStatus.PENDING,
        hold_until__gt=now,
        requested_starts_at_utc__isnull=False,
        requested_starts_at_utc__gte=since,
        requested_starts_at_utc__lte=until,
    ).select_related("lesson")
    if exclude_request is not None:
        holds = holds.exclude(pk=exclude_request.pk)
    for hold in holds:
        starts_at = hold.requested_starts_at_utc
        intervals.append(
            (starts_at, starts_at + timedelta(minutes=hold.lesson.duration_minutes))
        )
    return intervals


def _is_free(slot_start, slot_end, window, busy):
    """Влезает ли урок, если вокруг занятого держать буферы окна.

    Буферы берём у окна, из которого нарезан кандидат: они описывают, сколько
    репетитору нужно свободного места вокруг занятия. Касание ровно на границе
    буфера — это ещё свободно.
    """
    for busy_start, busy_end in busy:
        if (
            slot_start < busy_end + window.buffer_after
            and slot_end > busy_start - window.buffer_before
        ):
            return False
    return True


def _mode_fits(window_mode, wanted_mode):
    return window_mode in (AvailabilityMode.ANY, wanted_mode)


def default_lesson_duration(student):
    """Длительность, с которой ученик обычно занимается."""
    series = (
        LessonSeries.objects.filter(student=student, is_active=True)
        .order_by("pk")
        .first()
    )
    return series.duration_minutes if series else Duration.SHORT


def default_lesson_mode(student):
    """Обычный формат занятий ученика."""
    # У ученика без профиля считаем, что онлайн: это формат по умолчанию.
    profile = getattr(student, "student_profile", None)
    return profile.default_mode if profile else Mode.ONLINE


def get_free_slots(
    student,
    date_from,
    date_to,
    duration_minutes=None,
    mode=None,
    now=None,
    exclude_lesson=None,
    exclude_request=None,
):
    """Свободные слоты, которые можно предложить ученику. Шаги 1–7 из §5 ТЗ.

    date_from и date_to — даты в календаре ученика. Возвращает список FreeSlot
    со временем в его поясе, по возрастанию.

    Длительность и формат по умолчанию берутся из того, как ученик занимается
    обычно; при переносе конкретного урока их передают явно.

    Ученику отдаётся только свободное: ни чужих занятий, ни даже факта их
    существования в выдаче нет (§5 ТЗ).

    При переносе конкретного урока его самого и его же запрос из занятого
    вычитают: иначе урок загораживает соседние слоты сам себе.
    """
    now = now or timezone.now()
    student_tz = ZoneInfo(student.timezone)
    tutor_tz = tutor_timezone()
    duration = duration_minutes or default_lesson_duration(student)
    wanted_mode = mode or default_lesson_mode(student)
    length = timedelta(minutes=duration)
    earliest = now + MIN_LEAD_TIME  # шаг 6

    # Окна заданы в днях репетитора, а диапазон ученик выбирает в своих. Пояса
    # разные, поэтому смотрим сутки с запасом с обеих сторон, а лишнее отсечём
    # уже по местной дате ученика.
    scan_from = date_from - timedelta(days=1)
    scan_to = date_to + timedelta(days=1)

    busy = _busy_intervals(
        scan_from,
        scan_to,
        now,
        exclude_lesson=exclude_lesson,
        exclude_request=exclude_request,
    )

    slots = []
    for day, windows in _windows_by_date(scan_from, scan_to).items():
        for window in windows:
            if not _mode_fits(window.mode, wanted_mode):  # шаг 2
                continue
            window_start = local_to_utc(day, window.time_from, tutor_tz)
            window_end = local_to_utc(day, window.time_to, tutor_tz)
            if window_end <= window_start:
                logger.warning("Окно доступности задом наперёд, пропускаю: %s", window)
                continue

            starts_at = window_start
            while starts_at + length <= window_end:  # шаг 3: слот целиком в окне
                local = starts_at.astimezone(student_tz)  # шаг 7
                if (
                    starts_at >= earliest
                    and date_from <= local.date() <= date_to
                    and _is_free(starts_at, starts_at + length, window, busy)
                ):
                    slots.append(
                        FreeSlot(
                            starts_at=local,
                            duration_minutes=duration,
                            mode=wanted_mode,
                            location=window.location,
                        )
                    )
                starts_at += SLOT_STEP

    return sorted(slots, key=lambda slot: slot.starts_at)


def _window_for(starts_at_utc, ends_at_utc, wanted_mode):
    """Окно доступности, в которое урок помещается целиком. None — такого нет.

    Нужно проверке одного слота: список слотов нарезается из окон, а здесь
    задача обратная — по времени найти окно, чтобы взять его буферы.
    """
    tutor_tz = tutor_timezone()
    local_day = starts_at_utc.astimezone(ZoneInfo(tutor_tz)).date()
    # Окно могло начаться накануне по календарю репетитора и тянуться за полночь.
    days = _windows_by_date(local_day - timedelta(days=1), local_day + timedelta(days=1))
    for day, windows in days.items():
        for window in windows:
            if not _mode_fits(window.mode, wanted_mode):
                continue
            window_start = local_to_utc(day, window.time_from, tutor_tz)
            window_end = local_to_utc(day, window.time_to, tutor_tz)
            if window_start <= starts_at_utc and ends_at_utc <= window_end:
                return window
    return None


def _busy_around(
    starts_at_utc, now, exclude_lesson=None, exclude_request=None, ignore_holds=False
):
    """Занятое время вокруг этого момента. Сутки в обе стороны хватает с запасом."""
    day = starts_at_utc.astimezone(UTC).date()
    return _busy_intervals(
        day - timedelta(days=1),
        day + timedelta(days=1),
        now,
        exclude_lesson=exclude_lesson,
        exclude_request=exclude_request,
        ignore_holds=ignore_holds,
    )


def slot_is_free(
    starts_at_utc,
    duration_minutes,
    mode,
    exclude_lesson=None,
    exclude_request=None,
    ignore_holds=False,
    now=None,
):
    """Можно ли поставить сюда урок: и окно есть, и время никем не занято.

    Это те же правила, по которым нарезаются свободные слоты, только для
    одного заранее известного времени. Отсечки в 24 часа здесь нет нарочно:
    подтверждать перенос репетитор может и за час до урока — запрещать это
    некому и незачем, ограничение касается только выбора слота учеником.
    """
    now = now or timezone.now()
    ends_at_utc = starts_at_utc + timedelta(minutes=duration_minutes)
    window = _window_for(starts_at_utc, ends_at_utc, mode)
    if window is None:
        return False
    busy = _busy_around(
        starts_at_utc,
        now,
        exclude_lesson=exclude_lesson,
        exclude_request=exclude_request,
        ignore_holds=ignore_holds,
    )
    return _is_free(starts_at_utc, ends_at_utc, window, busy)


def slot_is_taken(
    starts_at_utc,
    duration_minutes,
    exclude_lesson=None,
    exclude_request=None,
    now=None,
):
    """Пересекается ли это время с чужим уроком или удержанным слотом.

    Проверка мягче, чем slot_is_free: окна доступности и буферы не смотрим.
    Она отвечает ровно на вопрос из §5 ТЗ про отмену отмены — «слот никем не
    занят». Урок, который когда-то поставили вне окон, вернуть можно.
    """
    now = now or timezone.now()
    ends_at_utc = starts_at_utc + timedelta(minutes=duration_minutes)
    busy = _busy_around(
        starts_at_utc,
        now,
        exclude_lesson=exclude_lesson,
        exclude_request=exclude_request,
    )
    return any(
        starts_at_utc < busy_end and ends_at_utc > busy_start
        for busy_start, busy_end in busy
    )


# --- Расписание глазами ученика. §7 ТЗ ---------------------------------------


def active_students():
    """Ученики, с которыми занимаемся сейчас. Архивные не в счёт."""
    return User.objects.filter(role=Role.STUDENT, is_archived=False).order_by(
        "full_name"
    )


@dataclass(frozen=True)
class TutorDay:
    """Один день репетитора: дата в его календаре и уроки всех учеников."""

    date: date
    lessons: list


def tutor_schedule(days=2, now=None):
    """Уроки репетитора на ближайшие дни, разложенные по его календарю.

    День считается по поясу репетитора, а не по UTC: иначе вечерний урок
    уезжает во «вчера» или «завтра» — смотря куда смотреть (§15 ТЗ).
    Показываем день целиком, включая уже прошедшие уроки: репетитору полезно
    видеть, что было с утра.
    """
    now = now or timezone.now()
    tz_name = tutor_timezone()
    today = now.astimezone(ZoneInfo(tz_name)).date()

    schedule = []
    for offset in range(days):
        day = today + timedelta(days=offset)
        starts = local_to_utc(day, time(0, 0), tz_name)
        ends = local_to_utc(day + timedelta(days=1), time(0, 0), tz_name)
        lessons = list(
            Lesson.objects.filter(
                status=LessonStatus.PLANNED,
                starts_at_utc__gte=starts,
                starts_at_utc__lt=ends,
            )
            .select_related("student")
            .order_by("starts_at_utc")
        )
        schedule.append(TutorDay(date=day, lessons=lessons))
    return schedule


@dataclass(frozen=True)
class ScheduleWeek:
    """Одна неделя списка: её понедельник в календаре ученика и уроки."""

    monday: date
    lessons: list


def upcoming_lessons(student, now=None, until=None):
    """Запланированные уроки ученика, которые ещё впереди, по возрастанию.

    Выборка всегда сужена по владельцу — это то самое правило из §13 ТЗ.
    """
    now = now or timezone.now()
    lessons = Lesson.objects.filter(
        student=student, status=LessonStatus.PLANNED, starts_at_utc__gte=now
    )
    if until is not None:
        lessons = lessons.filter(starts_at_utc__lt=until)
    return lessons.order_by("starts_at_utc")


def next_lesson(student, now=None):
    """Ближайший урок или None, если впереди пусто."""
    return upcoming_lessons(student, now=now).first()


def past_lessons(student, now=None, limit=None, offset=0):
    """Уроки, которые уже прошли: свежие сверху.

    Перенесённые не показываем: на их месте в списке стоит новый урок, а две
    строки об одном и том же занятии только путают.

    limit и offset нужны кабинету: прошедшие уроки он показывает по три,
    остальные — по кнопке «Показать ещё». Срез делает база, а не питон.
    """
    now = now or timezone.now()
    lessons = (
        Lesson.objects.filter(student=student, starts_at_utc__lt=now)
        .exclude(status=LessonStatus.MOVED)
        .order_by("-starts_at_utc")
    )
    if limit is None:
        return lessons[offset:] if offset else lessons
    return lessons[offset : offset + limit]


def schedule_weeks(student, now=None, weeks=None):
    """Ближайшие уроки, разложенные по неделям календаря ученика.

    Неделя считается от понедельника местной даты ученика: он видит расписание
    своей недели, а не недели по UTC, где вечер воскресенья — уже понедельник.
    """
    now = now or timezone.now()
    horizon = SCHEDULE_HORIZON if weeks is None else timedelta(weeks=weeks)
    student_tz = ZoneInfo(student.timezone)

    by_monday = {}
    for lesson in upcoming_lessons(student, now=now, until=now + horizon):
        local_date = lesson.starts_at_utc.astimezone(student_tz).date()
        monday = local_date - timedelta(days=local_date.weekday())
        by_monday.setdefault(monday, []).append(lesson)

    return [
        ScheduleWeek(monday=monday, lessons=lessons)
        for monday, lessons in sorted(by_monday.items())
    ]


def lesson_location(lesson):
    """Куда подключаться или куда идти. Пустая строка, если не задано.

    У урока есть своё место, только если оно отличается от обычного, — тогда
    оно и главнее. В остальных случаях берём из профиля то, что подходит
    формату: ссылку на созвон для онлайна, адрес для очного.
    """
    if lesson.location_override:
        return lesson.location_override
    profile = getattr(lesson.student, "student_profile", None)
    if profile is None:
        return ""
    return profile.meet_link if lesson.mode == Mode.ONLINE else profile.offline_note


def current_homework(student, now=None):
    """Домашка, срок которой ещё не вышел. Ближайшая по сроку — первая."""
    now = now or timezone.now()
    return Homework.objects.filter(
        lesson__student=student, due_at_utc__gte=now
    ).order_by("due_at_utc")


# --- Файлы: сохранение и права доступа. §13 ТЗ -------------------------------


# Сколько ученик может прислать за сутки и когда диск пора беречь. Полный диск
# останавливает базу, а с ней и весь сайт.
DAILY_UPLOAD_BYTES = 150 * 1024 * 1024
MIN_FREE_DISK = 1024**3
LOW_FREE_DISK = 2 * 1024**3  # здесь уже жалуется /health/, но файлы ещё берём


def free_disk_space():
    """Сколько байт свободно там, где лежат файлы."""
    folder = Path(settings.MEDIA_ROOT)
    # Папки ещё нет, пока не загрузили первый файл.
    return shutil.disk_usage(folder if folder.exists() else settings.BASE_DIR).free


def is_disk_low():
    return free_disk_space() < LOW_FREE_DISK


def reserve_uploads(student, sizes):
    """Пропустить присланные файлы или отказать, пока их ещё не открывали.

    `sizes` — вес каждого в байтах. Зовётся вне транзакции: испорченный файл
    откатит сохранение, а попытка должна остаться посчитанной.
    """
    sizes = list(sizes)
    if not sizes:
        return
    limit, _window = ACTION_LIMITS[ActionKind.UPLOAD]
    if action_count(ActionKind.UPLOAD, student.pk) + len(sizes) > limit:
        raise ValidationError(
            _("Слишком много файлов подряд. Пришлите остальные через час."),
            code="too_often",
        )
    today = Attachment.objects.filter(
        uploaded_by=student, created_at__gte=timezone.now() - timedelta(days=1)
    ).aggregate(total=Sum("size"))["total"]
    if (today or 0) + sum(sizes) > DAILY_UPLOAD_BYTES:
        raise ValidationError(
            _("За сутки можно прислать не больше %(limit)s МБ. Остальное — завтра.")
            % {"limit": DAILY_UPLOAD_BYTES // 1024 // 1024},
            code="too_much",
        )
    if free_disk_space() < MIN_FREE_DISK:
        logger.error("На сервере кончается место, файлы учеников не принимаются")
        raise ValidationError(
            _("Сейчас файлы не принимаются. Репетитор уже знает, попробуйте позже."),
            code="disk_full",
        )
    ActionAttempt.objects.bulk_create(
        ActionAttempt(kind=ActionKind.UPLOAD, key=str(student.pk)) for _size in sizes
    )


# Номер замка в базе. Любое число, лишь бы одно на сайт и на бота.
PICTURE_LOCK = 720_501


@contextmanager
def _one_picture_at_a_time():
    """Обрабатывать картинки по одной на весь сервер.

    Каждая на секунду занимает сотню мегабайт. По одной это незаметно, а
    десять сразу маленькому серверу не по силам. Замок в базе, а не в памяти:
    процессов у сайта несколько, и бот тоже отдельный.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", [PICTURE_LOCK])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [PICTURE_LOCK])


def _prepare_in_turn(uploaded):
    with _one_picture_at_a_time():
        return prepare_upload(uploaded)


def save_attachments(obj, files, uploaded_by):
    """Проверить пачку файлов и привязать её к объекту. Возвращает Attachment'ы.

    Единственное место, где создаётся Attachment: и кабинет, и админка, и бот
    заходят сюда, иначе правила «10 МБ, 10 штук, heic в jpg» разъедутся.
    """
    prepared = [_prepare_in_turn(uploaded) for uploaded in validate_uploads(files)]
    return [
        Attachment.objects.create(
            content_object=obj,
            file=item.content,
            original_name=item.original_name[:255],
            mime=item.mime,
            size=item.size,
            uploaded_by=uploaded_by,
        )
        for item in prepared
    ]


def can_read_attachment(user, attachment):
    """Виден ли файл этому пользователю.

    Репетитору видно всё, ученику — только то, что висит на его домашке или
    на сообщении из его ленты. Всё остальное недоступно, включая файлы,
    которые ученик когда-то загрузил сам, но объект уже не его.
    """
    if not user.is_authenticated:
        return False
    if user.role == Role.TUTOR:
        return True

    owner = attachment.content_object
    if isinstance(owner, Homework):
        return owner.lesson.student_id == user.pk
    if isinstance(owner, Message):
        return owner.thread.student_id == user.pk
    # Незнакомый тип объекта — значит, правил для него ещё нет. Молча
    # отдавать файл в таком случае нельзя.
    return False


# Файл пишется на диск раньше, чем строка в базу. Моложе суток не трогаем:
# вдруг его загружают прямо сейчас.
ORPHAN_AGE = timedelta(days=1)


def orphan_files(now=None):
    """Вложения на диске, про которые база не знает. Список путей.

    Берутся от прерванных загрузок и от удалений до того, как файлы начали
    уходить вместе со строкой. Смотрим только в attachments: картинки
    лендинга лежат рядом, но к вложениям не относятся.
    """
    now = now or timezone.now()
    root = Path(settings.MEDIA_ROOT)
    known = set(Attachment.objects.values_list("file", flat=True))
    return sorted(
        path
        for path in (root / "attachments").rglob("*")
        if path.is_file()
        and str(path.relative_to(root)) not in known
        and path.stat().st_mtime < (now - ORPHAN_AGE).timestamp()
    )


# --- Лента обратной связи. §7 ТЗ --------------------------------------------


def get_thread(student):
    """Лента ученика. Заводится при первом обращении — она всегда одна."""
    thread, _created = Thread.objects.get_or_create(student=student)
    return thread


def post_message(
    student,
    author,
    text="",
    files=(),
    homework=None,
    is_submission=False,
    draft=None,
):
    """Положить сообщение в ленту ученика. Отсюда пишут и сайт, и бот.

    `student` — чья лента, `author` — кто пишет: ученик или репетитор.
    `draft` — черновик бота, файлы которого уже сохранены и просто переезжают.
    Возвращает созданное сообщение.

    Частоту считаем только ученику: каждое его сообщение будит репетитора
    уведомлением. Ответы самого репетитора не ограничиваем — он и есть тот,
    кого мы бережём.
    """
    files = list(files)
    if author.role != Role.TUTOR:
        if len(text) > MAX_MESSAGE_LENGTH:
            raise ValidationError(_too_long(), code="too_long")
        check_action_limit(
            ActionKind.MESSAGE,
            author.pk,
            _("Слишком много сообщений подряд. Отправьте следующее чуть позже."),
        )
        reserve_uploads(author, [uploaded.size for uploaded in files])
    return _post_message(student, author, text, files, homework, is_submission, draft)


def _too_long():
    return _("Слишком длинно: в одном сообщении помещается %(limit)s знаков.") % {
        "limit": MAX_MESSAGE_LENGTH
    }


@transaction.atomic
def _post_message(student, author, text, files, homework, is_submission, draft):
    """Само сохранение. Отдельно от лимитов: откат их снимать не должен."""
    thread = get_thread(student)
    message = Message.objects.create(
        thread=thread,
        author=author,
        text=text.strip(),
        homework=homework,
        is_submission=is_submission,
    )
    if files:
        save_attachments(message, files, uploaded_by=author)
    if draft is not None:
        draft.attachments.update(
            content_type=ContentType.objects.get_for_model(Message),
            object_id=message.pk,
        )

    thread.last_message_at = message.created_at
    # Счётчик растёт у того, кому сообщение адресовано, — у второй стороны.
    if author.role == Role.TUTOR:
        thread.unread_for_student += 1
    else:
        thread.unread_for_tutor += 1
    thread.save(
        update_fields=["last_message_at", "unread_for_student", "unread_for_tutor"]
    )

    notify_about_message(message)
    return message


# --- Черновик в боте. §9 ТЗ ---------------------------------------------------


@dataclass(frozen=True)
class DraftState:
    """Что накопилось в черновике и что в него не попало."""

    files: int
    texts: int
    # Сколько файлов не поместилось: больше MAX_FILES в одну отправку не берём.
    dropped: int = 0
    # Почему не взяли остальные файлы, готовыми фразами.
    refused: tuple = ()

    @property
    def is_empty(self):
        return not self.files and not self.texts


@transaction.atomic
def add_to_draft(student, text="", files=(), homework_id=None):
    """Дописать присланное боту в черновик ученика. Возвращает DraftState.

    Файлы проверяем и сохраняем сразу, каждый отдельно: о непрочитанном снимке
    человеку надо сказать, пока он держит телефон над тетрадью, и остальные
    страницы из-за него не теряются.

    Лимиты на файлы бот проверяет раньше, до скачивания: см. reserve_uploads.
    """
    refused = []
    BotDraft.objects.get_or_create(student=student)
    draft = BotDraft.objects.select_for_update().get(student=student)
    if text:
        # +1 на перевод строки: send_draft склеивает куски через него.
        if sum(len(part) + 1 for part in draft.texts) + len(text) > MAX_MESSAGE_LENGTH:
            refused.append(str(_too_long()))
        else:
            draft.texts.append(text)
    # Домашку выбирают один раз, в начале. «Просто вопрос» (None) уже
    # накопленную привязку не сбрасывает.
    if homework_id is not None:
        draft.homework = homework_for_student(student, homework_id)
    draft.save(update_fields=["texts", "homework"])

    count = draft.attachments.count()
    dropped = 0
    for uploaded in files:
        if count >= MAX_FILES:
            dropped += 1
            continue
        try:
            save_attachments(draft, [uploaded], uploaded_by=student)
        except ValidationError as error:
            refused.extend(error.messages)
        else:
            count += 1

    state = DraftState(count, len(draft.texts), dropped, tuple(refused))
    if state.is_empty:
        draft.delete()
    return state


@transaction.atomic
def send_draft(student):
    """Отправить черновик репетитору одним сообщением. None — отправлять нечего.

    Блокировка строки нужна, чтобы работа ушла один раз: кнопку и таймер
    отделяют мгновения. Отказ (слишком часто) черновик не теряет — откатится
    вся транзакция.
    """
    draft = (
        BotDraft.objects.select_for_update(of=("self",))
        .select_related("homework")
        .filter(student=student)
        .first()
    )
    if draft is None:
        return None
    message = post_message(
        student=student,
        author=student,
        text="\n".join(draft.texts),
        homework=draft.homework,
        # То же правило, что и в кабинете: файл к домашке — это сдача работы.
        is_submission=bool(draft.homework and draft.attachments.exists()),
        draft=draft,
    )
    draft.delete()
    return message


def students_with_drafts():
    """У кого лежит неотправленное. Бот спрашивает об этом при запуске."""
    return [
        draft.student
        for draft in BotDraft.objects.filter(
            student__is_archived=False
        ).select_related("student")
    ]


def notify_about_message(message):
    """Положить в очередь уведомление второй стороне о сообщении в ленте.

    Кому и что — зависит от того, кто написал. Ответ репетитора по конкретной
    домашке — это «домашка проверена», без домашки — просто ответ в ленте:
    в §10 ТЗ это два разных события.
    """
    student = message.thread.student
    files = message.attachments.count()

    if message.author.role != Role.TUTOR:
        tutor = get_tutor()
        if tutor is None:
            # Сообщение ученика уже записано, и терять его нельзя: эта
            # функция зовётся внутри транзакции post_message, так что
            # исключение отсюда откатило бы и саму ленту. Жалуемся в лог,
            # а уведомление пропускаем — get_tutor уже объяснил, почему.
            logger.error(
                "Сообщение #%s записано, но уведомить репетитора некому.",
                message.pk,
            )
            return None
        return enqueue(
            tutor,
            NotificationKind.NEW_MESSAGE,
            f"message:{message.pk}",
            # Домашку передаём явно: по её пометке ответ репетитора реплаем
            # в боте попадёт в ту же домашку, что и в админке (§10 ТЗ).
            notifications.new_message(
                tutor, student, message, files, message.homework
            ),
        )

    if message.homework_id:
        return enqueue(
            student,
            NotificationKind.HOMEWORK_CHECKED,
            f"message:{message.pk}",
            notifications.homework_checked(student, message, files),
            link=_cabinet_link(student, "homework", message.homework_id),
        )
    return enqueue(
        student,
        NotificationKind.THREAD_REPLY,
        f"message:{message.pk}",
        notifications.thread_reply(student, message, files),
        link=_cabinet_link(student, "feedback"),
    )


@transaction.atomic
def mark_thread_read(student, reader):
    """Отметить ленту прочитанной тем, кто её сейчас открыл.

    Обнуляем счётчик читателя и проставляем read_at чужим сообщениям: своим
    оно ни к чему, а «прочитано» — это про сообщения собеседника.
    """
    thread = get_thread(student)
    unread = thread.messages.filter(read_at__isnull=True).exclude(author=reader)
    # update() идёт мимо save(), поэтому время берём явным timezone.now() —
    # наивному значению тут взяться неоткуда.
    unread.update(read_at=timezone.now())

    field = "unread_for_tutor" if reader.role == Role.TUTOR else "unread_for_student"
    if getattr(thread, field):
        setattr(thread, field, 0)
        thread.save(update_fields=[field])
    return thread


def thread_messages(student):
    """Лента целиком, снизу вверх по времени, вместе с файлами."""
    return (
        Message.objects.filter(thread__student=student)
        .select_related("author", "homework", "homework__lesson")
        .prefetch_related("attachments")
        .order_by("created_at")
    )


def unread_for_student(student):
    """Сколько непрочитанных ответов ждёт ученика. Для плашки на главной."""
    thread = Thread.objects.filter(student=student).first()
    return thread.unread_for_student if thread else 0


@dataclass(frozen=True)
class UnreadThread:
    """Лента, в которой ждут ответа репетитора."""

    student: object
    count: int
    last: object


def unread_threads(limit=10):
    """Кому репетитор ещё не ответил: кто, сколько сообщений и о чём последнее.

    Свежие сверху. Больше десяти лент в очереди — это уже не список, а повод
    сесть и разобрать всё разом, поэтому длину ограничиваем.
    """
    threads = (
        Thread.objects.filter(unread_for_tutor__gt=0)
        .select_related("student")
        .order_by("-last_message_at")[:limit]
    )
    return [
        UnreadThread(
            student=thread.student,
            count=thread.unread_for_tutor,
            last=(
                thread.messages.select_related("homework")
                .order_by("created_at")
                .last()
            ),
        )
        for thread in threads
    ]


@transaction.atomic
def reply_in_thread(student, tutor, text="", files=(), homework=None):
    """Ответ репетитора в ленту ученика. Одна дверь для кабинета, админки и бота.

    Всё, что отличает ответ от обычного сообщения, собрано здесь, а не у
    каждого интерфейса по-своему (§2 ТЗ):

    - ответ по домашке даёт событие «домашка проверена», без домашки — «ответ
      в ленте». Это решает notify_about_message по тому, привязана домашка
      или нет (§10 ТЗ);
    - ответил — значит прочитал: счётчик непрочитанного гаснет здесь же.
      Иначе лента навсегда осталась бы в списке ждущих ответа.

    Домашку сюда передают уже найденной среди домашек этого ученика: и в боте,
    и в кабинете её номер приходит снаружи, а чужую привязывать нельзя (§13 ТЗ).
    """
    message = post_message(
        student=student, author=tutor, text=text, files=files, homework=homework
    )
    mark_thread_read(student, tutor)
    return message


@dataclass(frozen=True)
class ChatRow:
    """Строка списка чатов: с кем лента, сколько непрочитанного, о чём последнее."""

    student: object
    unread: int
    last: object


def chat_rows():
    """Ленты всех активных учеников. §16 ТЗ.

    Сверху те, где есть непрочитанное, дальше по времени последнего сообщения.
    Ученики, с которыми переписки ещё не было, тоже в списке и лежат последними:
    первым в ленту может написать и репетитор, а завести разговор больше
    неоткуда.

    Архивных здесь нет: их переписка читается из карточки ученика, а писать
    туда уже некому — кабинет и бот у них закрыты.
    """
    students = list(active_students().select_related("thread"))
    threads = {student.pk: getattr(student, "thread", None) for student in students}

    # Последнее сообщение каждой ленты одним запросом, а не по запросу на
    # строку: список чатов — это весь список учеников.
    last_messages = {}
    ids = [thread.pk for thread in threads.values() if thread is not None]
    for message in (
        Message.objects.filter(thread_id__in=ids)
        .select_related("author", "homework")
        .order_by("created_at")
    ):
        last_messages[message.thread_id] = message

    rows = []
    for student in students:
        thread = threads[student.pk]
        rows.append(
            ChatRow(
                student=student,
                unread=thread.unread_for_tutor if thread else 0,
                last=last_messages.get(thread.pk) if thread else None,
            )
        )
    # Ключ сортировки: сперва непрочитанные, внутри — свежие сверху. У ленты
    # без сообщений времени нет вовсе, и ноль ставит её в самый низ.
    rows.sort(
        key=lambda row: (
            0 if row.unread else 1,
            -(row.last.created_at.timestamp() if row.last else 0),
            row.student.full_name,
        )
    )
    return rows


# --- Домашние задания. §7 ТЗ -------------------------------------------------


@dataclass(frozen=True)
class HomeworkCard:
    """Домашка вместе с тем, что о ней нужно знать в списке."""

    homework: object
    is_submitted: bool
    is_checked: bool

    @property
    def lesson(self):
        return self.homework.lesson


def _homework_state(homework):
    """Сдано ли задание и ответил ли на сдачу репетитор.

    Сдача — сообщение ученика с пометкой is_submission. Проверено — ответ
    репетитора по этой же домашке, пришедший после последней сдачи: если
    ученик дослал ещё лист, работа снова ждёт проверки.
    """
    submissions = [
        message
        for message in homework.messages.all()
        if message.is_submission and message.author.role == Role.STUDENT
    ]
    if not submissions:
        return False, False
    last_submitted_at = max(message.created_at for message in submissions)
    checked = any(
        message.author.role == Role.TUTOR and message.created_at > last_submitted_at
        for message in homework.messages.all()
    )
    return True, checked


def homework_cards(student):
    """Все домашки ученика: ближайший срок сверху, просроченные и старые ниже."""
    homeworks = (
        Homework.objects.filter(lesson__student=student)
        .select_related("lesson")
        .prefetch_related("attachments", "messages__author")
        .order_by("-due_at_utc")
    )
    return [
        HomeworkCard(homework=homework, is_submitted=submitted, is_checked=checked)
        for homework in homeworks
        for submitted, checked in [_homework_state(homework)]
    ]


def homework_card(homework):
    """То же самое для одной домашки — для её карточки."""
    submitted, checked = _homework_state(homework)
    return HomeworkCard(homework=homework, is_submitted=submitted, is_checked=checked)


@dataclass(frozen=True)
class StudentProgress:
    """Сколько сделано. Только счёт: оценок за темы репетитор не ставит."""

    lessons: int
    assigned: int
    submitted: int
    checked: int


def lessons_done(student):
    """Сколько уроков проведено. Только с отметкой «проведён».

    Считаем по самим урокам, а не по lessons_done_count: тот счётчик нужен
    для приглашения оставить отзыв и правится руками в админке.
    """
    return Lesson.objects.filter(student=student, status=LessonStatus.DONE).count()


def student_progress(student):
    """Прогресс для главной кабинета. None — показывать пока нечего."""
    lessons = lessons_done(student)
    cards = homework_cards(student)
    if not lessons and not cards:
        return None
    return StudentProgress(
        lessons=lessons,
        assigned=len(cards),
        submitted=sum(card.is_submitted for card in cards),
        checked=sum(card.is_checked for card in cards),
    )


# Насколько назад смотрим в поисках несданных работ. Домашка полугодовой
# давности — это уже не «сегодняшнее дело», а строка в списке заданий.
DEBT_DEPTH = timedelta(days=14)


def overdue_homework(now=None, depth=DEBT_DEPTH):
    """Несданные домашки, у которых вышел срок. Свежие сверху. §16 ТЗ.

    Это выборка про всех учеников разом, а не про одного: она нужна и сводке
    репетитора, и экрану «Сегодня» в его кабинете. Одно место — один ответ на
    вопрос «кто не сдал», иначе в сводке и на экране окажутся разные списки.
    """
    now = now or timezone.now()
    homeworks = (
        Homework.objects.filter(
            due_at_utc__lt=now,
            due_at_utc__gte=now - depth,
            # С архивных уже не спрашиваем: сдать работу они не могут.
            lesson__student__is_archived=False,
        )
        .select_related("lesson", "lesson__student")
        .prefetch_related("messages__author")
        .order_by("-due_at_utc")
    )
    cards = [homework_card(homework) for homework in homeworks]
    return [card for card in cards if not card.is_submitted]


def homework_choices(student):
    """Домашки, к которым ученик может привязать сообщение в ленте."""
    return (
        Homework.objects.filter(lesson__student=student)
        .select_related("lesson")
        .order_by("-due_at_utc")
    )


def homework_for_student(student, homework_id):
    """Домашка этого ученика по номеру. Чужая не найдётся (§13 ТЗ).

    Номер приходит из кнопки в боте, а кнопку можно прислать любую, поэтому
    выборка всегда сужена по владельцу.
    """
    return homework_choices(student).filter(pk=homework_id).first()


def get_homework(homework_id):
    """Домашка по номеру вместе с уроком и учеником. Для кабинета репетитора."""
    return (
        Homework.objects.filter(pk=homework_id)
        .select_related("lesson", "lesson__student")
        .first()
    )


def homework_messages(homework):
    """Всё, что прислано и сказано по этому заданию, снизу вверх по времени."""
    return (
        homework.messages.select_related("author")
        .prefetch_related("attachments")
        .order_by("created_at")
    )


def save_homework(homework, files=(), author=None):
    """Сохранить задание и приложить к нему файлы. §8 и §16 ТЗ.

    Одна дверь для админки и кабинета: задание — это строка в базе плюс файлы
    с условием, и собираться они должны одинаково, откуда бы ни пришли.

    Транзакции здесь нет нарочно. Файл проверяется по заголовку заранее, а
    обрыв внутри вскрывается только при распаковке — то есть уже здесь. Откат
    в этом месте потерял бы и само задание, поэтому сохранённое остаётся
    сохранённым, а про файлы зовущий говорит отдельно.
    """
    homework.save()
    if files:
        save_attachments(homework, files, uploaded_by=author)
    return homework


# Сколько уроков предлагаем на выбор при создании задания — по столько же
# назад и вперёд. Константа своя, а не общая с карточкой ученика: та живёт
# ниже по файлу, и на момент объявления этой функции её ещё нет.
HOMEWORK_LESSON_ROWS = 5


def homework_lesson_choices(student, now=None, rows=HOMEWORK_LESSON_ROWS):
    """Уроки, к которым задают домашку: последние прошедшие и ближайшие.

    Не все уроки ученика подряд: за год их набегает сотня, и выбирать из
    такого списка нечего. Задание дают либо по только что прошедшему уроку,
    либо вперёд — к ближайшему.

    Возвращается queryset, а не список: из него форма делает поле выбора, и
    он же проверяет присланный номер. Выборка сужена по ученику, поэтому
    чужой урок в неё не пройдёт (§13 ТЗ).
    """
    now = now or timezone.now()
    ids = [lesson.pk for lesson in past_lessons(student, now=now, limit=rows)]
    ids += [lesson.pk for lesson in upcoming_lessons(student, now=now)[:rows]]
    return (
        Lesson.objects.filter(student=student, pk__in=ids)
        .select_related("student")
        .order_by("-starts_at_utc")
    )


@dataclass(frozen=True)
class HomeworkQueue:
    """Домашки, разложенные по тому, чьего действия они ждут. §16 ТЗ."""

    # Работа прислана, ответа репетитора ещё нет — это его долг.
    to_check: list
    # Срок вышел, работы нет — это долг ученика.
    debts: list
    # Задано, срок ещё впереди: ждать нечего, но видеть полезно — иначе
    # только что заданная домашка исчезала бы из списка до самого срока.
    in_progress: list


def homework_queue(student=None):
    """Домашки списком: что ждёт проверки, что не сдано, что ещё в работе.

    Фильтр по ученику — тот же список, суженный до одного человека (§16 ТЗ).
    Состояние каждой домашки считает тот же homework_card, что и кабинет
    ученика: «сдано» и «проверено» не могут значить у двоих разное.
    """
    homeworks = (
        Homework.objects.select_related("lesson", "lesson__student")
        .prefetch_related("attachments", "messages__author")
        .order_by("-due_at_utc")
    )
    if student is None:
        homeworks = homeworks.filter(lesson__student__is_archived=False)
    else:
        homeworks = homeworks.filter(lesson__student=student)

    now = timezone.now()
    cards = [homework_card(homework) for homework in homeworks]
    return HomeworkQueue(
        to_check=[card for card in cards if card.is_submitted and not card.is_checked],
        debts=[
            card
            for card in cards
            if not card.is_submitted and card.homework.due_at_utc < now
        ],
        # Заданное переворачиваем: у него срок впереди, и первым полезно
        # видеть ближайший, а не самый дальний.
        in_progress=[
            card
            for card in reversed(cards)
            if not card.is_submitted and card.homework.due_at_utc >= now
        ],
    )


# --- Отзывы. §7 ТЗ -----------------------------------------------------------


@transaction.atomic
def create_review(student, rating, text, author_role=AuthorRole.STUDENT,
                  is_anonymous=False, language=None):
    """Сохранить отзыв ученика. Правки и удаление не предусмотрены (§7 ТЗ).

    Язык берём из профиля, если не сказано иначе: на сайте отзыв показывается
    как есть, поэтому важно, на каком языке он написан.

    Частота ограничена: каждый отзыв — уведомление репетитору, и без порога
    один ученик заваливает его за минуту.
    """
    check_action_limit(
        ActionKind.REVIEW,
        student.pk,
        _("Отзыв уже отправлен. Следующий можно будет оставить завтра."),
    )
    review = Review(
        student=student,
        rating=rating,
        text=text.strip(),
        author_role=author_role,
        is_anonymous=is_anonymous,
        language=language or student.language,
    )
    # objects.create() валидаторы поля не запускает — с ним в базу проходили
    # и rating=99, и author_role длиннее поля (последний ронял хендлер бота
    # ошибкой базы). full_clean() проверяет ровно то же, что проверила бы
    # форма кабинета, и это единственный вход для отзыва: и сайт, и бот здесь.
    review.full_clean()
    review.save()
    notify_tutor_about_review(review)
    return review


def student_reviews(student):
    """Отзывы этого ученика, свежие сверху. Правок и удаления нет (§7 ТЗ)."""
    return Review.objects.filter(student=student)


def notify_tutor_about_review(review):
    """Положить в очередь уведомление репетитору о новом отзыве (§10 ТЗ)."""
    tutor = get_tutor()
    if tutor is None:
        return None
    return enqueue(
        tutor,
        NotificationKind.NEW_REVIEW,
        f"review:{review.pk}",
        notifications.new_review(tutor, review),
    )


# --- Ученики глазами репетитора. §16 ТЗ ---------------------------------------

# Сколько строк показывает карточка ученика в каждом блоке. Карточка отвечает
# на вопрос «что с человеком сейчас», а не хранит всю историю: за ней есть
# админка, куда карточка и ссылается.
CARD_ROWS = 5


@dataclass(frozen=True)
class StudentRow:
    """Строка списка учеников: по ней видно, надо ли сюда заходить."""

    student: object
    next_lesson: object
    unread: int
    debts: int
    # None — абонемента нет: платит по одному занятию или ещё не начал.
    balance: object = None
    lessons_done: int = 0

    @property
    def profile(self):
        # Профиль ученику заводит сигнал, но у баз, наполненных до него,
        # его может не быть. Шаблону нужно, чтобы строка всё равно рисовалась.
        return getattr(self.student, "student_profile", None)


def archived_students():
    """Ученики в архиве. В списке они лежат отдельно, ниже активных (§16 ТЗ)."""
    return User.objects.filter(role=Role.STUDENT, is_archived=True).order_by(
        "full_name"
    )


def any_student(pk):
    """Ученик по номеру, включая архивных. Для карточки в кабинете репетитора.

    Отдельно от get_student: тот отвечает на вопрос «кто это пишет боту», и
    архивных отдавать ему нельзя — у них кабинет и бот закрыты. А карточка
    архивного ученика открываться должна: список показывает их отдельно,
    и по ним ходят за историей.
    """
    return (
        User.objects.filter(pk=pk, role=Role.STUDENT)
        .select_related("student_profile")
        .first()
    )


def students_overview(now=None):
    """Все ученики строками: активные и архивные. Возвращает пару списков.

    Считаем всех разом, а не по одному на строку: ближайший урок, непрочитанное
    и долги — это три запроса на весь список, а не три на каждого ученика.
    """
    now = now or timezone.now()
    students = list(
        User.objects.filter(role=Role.STUDENT)
        .select_related("student_profile")
        .order_by("full_name")
    )
    ids = [student.pk for student in students]

    # Ближайший урок каждого: уроки уже отсортированы по времени, поэтому
    # первый попавшийся для ученика он и есть.
    next_lessons = {}
    for lesson in Lesson.objects.filter(
        student_id__in=ids, status=LessonStatus.PLANNED, starts_at_utc__gte=now
    ).order_by("starts_at_utc"):
        next_lessons.setdefault(lesson.student_id, lesson)

    unread = dict(
        Thread.objects.filter(student_id__in=ids).values_list(
            "student_id", "unread_for_tutor"
        )
    )
    # Долги считаем той же функцией, что и экран «Сегодня»: иначе на двух
    # страницах кабинета окажутся разные ответы на вопрос «кто не сдал».
    debts = Counter(card.lesson.student_id for card in overdue_homework(now=now))
    balances = subscription_balances(ids, now=now)
    done = Counter(
        Lesson.objects.filter(
            student_id__in=ids, status=LessonStatus.DONE
        ).values_list("student_id", flat=True)
    )

    rows = [
        StudentRow(
            student=student,
            next_lesson=next_lessons.get(student.pk),
            unread=unread.get(student.pk, 0),
            debts=debts.get(student.pk, 0),
            balance=balances.get(student.pk),
            lessons_done=done[student.pk],
        )
        for student in students
    ]
    return (
        [row for row in rows if not row.student.is_archived],
        [row for row in rows if row.student.is_archived],
    )


@dataclass(frozen=True)
class StudentCard:
    """Всё про одного ученика на одной странице. §16 ТЗ."""

    student: object
    series: list
    upcoming: list
    past: list
    homework: list
    thread: object
    messages: list
    reviews: list
    # Урок, к которому логично привязать новое задание: домашку задают к
    # уроку, а не человеку, и без подсказки её пришлось бы искать в общем
    # списке всех уроков всех учеников.
    lesson_for_homework: object
    lessons_done: int
    balance: object
    # Прошли, но без отметки: пока её нет, в абонементе они не посчитаны.
    unmarked: list

    @property
    def profile(self):
        return getattr(self.student, "student_profile", None)

    @property
    def unread(self):
        return self.thread.unread_for_tutor


def recent_messages(student, limit=CARD_ROWS):
    """Хвост ленты: последние сообщения, снизу вверх по времени.

    Ленту целиком карточка не показывает — за ней есть своя страница. Срез
    делает база: разворачиваем уже отобранные строки, а не всю переписку.
    """
    latest = thread_messages(student).order_by("-created_at")[:limit]
    return list(reversed(latest))


def student_card(student, now=None):
    """Собрать карточку ученика для кабинета репетитора. §16 ТЗ.

    Ленту не помечаем прочитанной: карточка её только показывает хвостом,
    а прочитана она тогда, когда репетитор открыл её целиком.
    """
    now = now or timezone.now()
    upcoming = list(upcoming_lessons(student, now=now)[:CARD_ROWS])
    past = list(past_lessons(student, now=now, limit=CARD_ROWS))
    return StudentCard(
        student=student,
        series=student_series(student),
        upcoming=upcoming,
        past=past,
        homework=homework_cards(student)[:CARD_ROWS],
        thread=get_thread(student),
        messages=recent_messages(student),
        reviews=list(student_reviews(student)),
        # Последний прошедший урок, а не ближайший будущий: задание дают по
        # тому, что уже прошло. Уроков нет вовсе — подставлять нечего.
        lesson_for_homework=past[0] if past else (upcoming[0] if upcoming else None),
        lessons_done=lessons_done(student),
        balance=subscription_balance(student, now=now),
        unmarked=unmarked_lessons(student=student, now=now),
    )


def student_notes(student):
    """Заметки репетитора об ученике. Только для страниц репетитора."""
    profile = StudentProfile.objects.filter(user=student).first()
    return profile.my_notes if profile else ""


def save_student_notes(student, notes):
    """Сохранить заметки репетитора об ученике. Ученик их не видит (§3 ТЗ).

    Профиль на всякий случай заводим: у ученика, созданного до появления
    сигнала, его может не быть, а заметку терять нельзя.
    """
    profile = ensure_student_profile(student)
    if profile is None:
        return None
    profile.my_notes = notes.strip()
    profile.save(update_fields=["my_notes"])
    return profile


# --- Уроки: отметки репетитора. §5 и §8 ТЗ -----------------------------------


class LessonStateError(ValidationError):
    """С уроком в таком состоянии этого сделать нельзя."""


def _lock_planned_lesson(lesson):
    """Перечитать урок под блокировкой и убедиться, что он ещё в расписании.

    Из «запланирован» урок уходит один раз: в проведённые, отменённые или
    перенесённые. Назад дороги нет, кроме undo_cancel. Перечитываем в тот же
    объект: у вызывающего он мог устареть, пока ученик отменял урок с телефона.
    """
    Lesson.objects.select_for_update().get(pk=lesson.pk)
    lesson.refresh_from_db(fields=["status", "starts_at_utc"])
    if lesson.status != LessonStatus.PLANNED:
        raise LessonStateError(
            _("Урока уже нет в расписании: его провели, отменили или перенесли.")
        )


def _close_pending_requests(lesson):
    """Урока в расписании больше нет — просьба его перенести ни о чём.

    Иначе она висит в «Ждут решения» и двое суток держит чужое время.
    """
    lesson.reschedule_requests.filter(status=RequestStatus.PENDING).update(
        status=RequestStatus.REJECTED, resolved_at=timezone.now(), hold_until=None
    )


@transaction.atomic
def mark_lesson_done(lesson, now=None):
    """Отметить урок проведённым.

    Здесь же растёт счётчик проведённых занятий: по нему срабатывает
    автопредложение оставить отзыв после пятого урока (§7 и §10 ТЗ).
    Повторная отметка ничего не меняет и второй раз не считается.
    """
    if lesson.status == LessonStatus.DONE:
        return lesson
    _lock_planned_lesson(lesson)
    if lesson.starts_at_utc > (now or timezone.now()):
        raise LessonStateError(_("Урок ещё не начался."))

    lesson.status = LessonStatus.DONE
    lesson.save(update_fields=["status"])
    _close_pending_requests(lesson)

    profile = getattr(lesson.student, "student_profile", None)
    if profile is None:
        return lesson

    profile.lessons_done_count += 1
    profile.save(update_fields=["lessons_done_count"])
    if profile.lessons_done_count >= REVIEW_AFTER_LESSONS:
        notify_student_about_review_invite(lesson.student)
    return lesson


@transaction.atomic
def cancel_lesson(lesson, by, reason=""):
    """Отменить урок. Отменил репетитор — ученику уходит уведомление (§10 ТЗ)."""
    if lesson.status == LessonStatus.CANCELLED:
        return lesson
    _lock_planned_lesson(lesson)

    lesson.status = LessonStatus.CANCELLED
    lesson.cancelled_by = by
    lesson.cancel_reason = reason
    lesson.save(update_fields=["status", "cancelled_by", "cancel_reason"])
    _close_pending_requests(lesson)

    if by == Role.TUTOR:
        enqueue(
            lesson.student,
            NotificationKind.LESSON_CANCELLED,
            f"lesson-cancelled:{lesson.pk}",
            notifications.lesson_cancelled(lesson.student, lesson, reason),
            link=_cabinet_link(lesson.student, "schedule"),
        )
    return lesson


@transaction.atomic
def undo_lesson_done(lesson):
    """Снять отметку «проведён», если её поставили по ошибке.

    Урок возвращается в «запланирован» и перестаёт считаться в абонементе.
    Дальше его можно отметить снова, перенести или отменить.
    """
    Lesson.objects.select_for_update().get(pk=lesson.pk)
    lesson.refresh_from_db(fields=["status"])
    if lesson.status != LessonStatus.DONE:
        raise LessonStateError(_("Этот урок не отмечен проведённым."))

    lesson.status = LessonStatus.PLANNED
    lesson.save(update_fields=["status"])
    StudentProfile.objects.filter(
        user_id=lesson.student_id, lessons_done_count__gt=0
    ).update(lessons_done_count=F("lessons_done_count") - 1)
    return lesson


def unmarked_lessons(student=None, now=None):
    """Уроки, которые уже закончились, а отметки «проведён» или отмены нет.

    Сайт не решает за репетитора, состоялся ли урок: ученик мог не прийти.
    Но без отметки урок не попадает в абонемент, поэтому такие уроки видны
    на «Сегодня», пока их не разберут. Старые сверху.
    """
    now = now or timezone.now()
    lessons = Lesson.objects.filter(
        status=LessonStatus.PLANNED, starts_at_utc__lt=now
    )
    if student is not None:
        lessons = lessons.filter(student=student)
    lessons = lessons.select_related("student").order_by("starts_at_utc")
    return [lesson for lesson in lessons if lesson.ends_at_utc <= now]


# --- Абонементы. §17 ТЗ --------------------------------------------------------


@dataclass(frozen=True)
class SubscriptionUse:
    """Абонемент и проведённые уроки, которые в него попали."""

    subscription: object
    lessons: list

    @property
    def paid(self):
        return self.subscription.lessons

    @property
    def used(self):
        return len(self.lessons)

    @property
    def left(self):
        return self.paid - self.used


@dataclass(frozen=True)
class SubscriptionBalance:
    """Сколько оплачено, сколько прошло и сколько осталось на сегодня."""

    # Те, где ещё есть занятия. Все кончились — последний, чтобы было видно
    # «8 из 8», а не пустое место.
    current: list
    # Израсходованные до конца: в счёт уже не входят.
    closed: list
    # Проведены после того, как оплаченные занятия кончились.
    extra: list
    next_payment_on: object
    today: date

    @property
    def paid(self):
        return sum(use.paid for use in self.current)

    @property
    def used(self):
        return sum(use.used for use in self.current)

    @property
    def left(self):
        return self.paid - self.used

    @property
    def is_payment_due(self):
        """День оплаты настал или прошёл, а новой оплаты ещё не вписали."""
        return self.next_payment_on is not None and self.next_payment_on <= self.today

    @property
    def needs_attention(self):
        return self.left == 0 or self.is_payment_due


def _balance(subscriptions, lessons, today, tz):
    """Разложить проведённые уроки по абонементам: и те и другие по порядку.

    Урок списывается с самого раннего абонемента, в котором ещё есть место,
    но не раньше даты, с которой тот действует. Поэтому остаток прошлой
    оплаты не сгорает, а бесплатное первое занятие не считается.
    """
    taken = {subscription.pk: [] for subscription in subscriptions}
    not_covered = []
    for lesson in lessons:
        day = lesson.starts_at_utc.astimezone(tz).date()
        for subscription in subscriptions:
            if (
                subscription.starts_on <= day
                and len(taken[subscription.pk]) < subscription.lessons
            ):
                taken[subscription.pk].append(lesson)
                break
        else:
            not_covered.append((day, lesson))

    uses = [SubscriptionUse(item, taken[item.pk]) for item in subscriptions]
    current = [use for use in uses if use.left] or uses[-1:]
    # Сверх оплаты — только после начала последнего действующего абонемента.
    # Уроки между двумя абонементами репетитор сам оставил за датой начала:
    # значит, за них заплатили отдельно.
    started = [item.starts_on for item in subscriptions if item.starts_on <= today]
    since = started[-1] if started else None
    return SubscriptionBalance(
        current=current,
        closed=[use for use in uses if use not in current],
        extra=[lesson for day, lesson in not_covered if since and day >= since],
        next_payment_on=subscriptions[-1].next_payment_on,
        today=today,
    )


def subscription_balances(student_ids, now=None):
    """Остатки сразу по многим ученикам: {id ученика: остаток}. Два запроса."""
    subscriptions = {}
    for item in Subscription.objects.filter(student_id__in=student_ids).order_by(
        "starts_on"
    ):
        subscriptions.setdefault(item.student_id, []).append(item)
    if not subscriptions:
        return {}

    # Только «проведён»: запланированные, отменённые и старые копии
    # перенесённых уроков в абонемент не попадают.
    lessons = {}
    for lesson in Lesson.objects.filter(
        student_id__in=subscriptions, status=LessonStatus.DONE
    ).order_by("starts_at_utc", "pk"):
        lessons.setdefault(lesson.student_id, []).append(lesson)

    tz = ZoneInfo(tutor_timezone())
    today = (now or timezone.now()).astimezone(tz).date()
    return {
        student_id: _balance(items, lessons.get(student_id, []), today, tz)
        for student_id, items in subscriptions.items()
    }


def subscription_balance(student, now=None):
    """Остаток одного ученика или None, если абонементов у него не было."""
    return subscription_balances([student.pk], now=now).get(student.pk)


def subscription_start_hint(student, now=None):
    """С какой даты предложить считать новый абонемент.

    Есть уроки сверх оплаты — с первого из них: новая оплата их и закрывает.
    Иначе с сегодняшнего дня.
    """
    now = now or timezone.now()
    balance = subscription_balance(student, now=now)
    if balance and balance.extra:
        return tutor_local_date(balance.extra[0].starts_at_utc)
    return tutor_local_date(now)


def get_subscription(pk):
    """Абонемент по номеру. Только для кабинета репетитора."""
    return Subscription.objects.filter(pk=pk).select_related("student").first()


def save_subscription(
    student, lessons, starts_on, next_payment_on=None, subscription=None
):
    """Вписать оплату или исправить её. Один ученик — одна оплата на дату."""
    if next_payment_on is not None and next_payment_on <= starts_on:
        raise ValidationError(
            _("Следующая оплата должна быть позже, чем начало абонемента.")
        )
    subscription = subscription or Subscription(student=student)
    subscription.lessons = lessons
    subscription.starts_on = starts_on
    subscription.next_payment_on = next_payment_on
    try:
        with transaction.atomic():
            subscription.save()
    except IntegrityError as error:
        raise ValidationError(
            _("Абонемент с этой даты у ученика уже есть. Исправьте его.")
        ) from error
    return subscription


def delete_subscription(subscription):
    """Убрать ошибочно вписанную оплату. Уроки остаются как были."""
    subscription.delete()


# --- Переносы и отмены. §5 ТЗ ------------------------------------------------


class RescheduleError(ValidationError):
    """Перенести или отменить нельзя: не сходятся правила §5 ТЗ.

    Наследуемся от ValidationError нарочно: и вьюхи кабинета, и хендлеры бота
    уже умеют показывать её `messages` человеку, и текст отказа готовит одно
    место — services, а не два интерфейса по-своему.
    """


class SlotTaken(RescheduleError):
    """Слот заняли между тем, как его показали, и тем, как выбрали (§15 ТЗ)."""


def _lock_calendar():
    """Занять расписание на время транзакции: дальше по одному.

    Слот — не строка в базе. Пока урока на него нет, блокировать нечего, и два
    подтверждения на одно время спокойно прошли бы оба: каждое проверило бы
    занятость до того, как второе создало урок (§15 ТЗ). Поэтому берём
    единственную строку, общую для всего расписания, — самого репетитора.
    Календарь у него один, и очередь из желающих в него записаться тоже одна.

    Зовётся только внутри transaction.atomic: блокировка живёт до конца
    транзакции, вне её она бессмысленна.
    """
    tutor = get_tutor()
    if tutor is None:
        return
    User.objects.select_for_update().filter(pk=tutor.pk).first()


def can_change_lesson(lesson, now=None):
    """Можно ли ученику трогать этот урок: переносить или отменять.

    Обе кнопки живут по одному правилу — не позже чем за сутки до начала (§5 ТЗ).
    """
    now = now or timezone.now()
    return (
        lesson.status == LessonStatus.PLANNED
        and lesson.starts_at_utc - now > MIN_LEAD_TIME
    )


def pending_request(lesson, now=None):
    """Запрос по этому уроку, который ждёт решения и ещё держит слот.

    Истёкшее удержание не считается. Через 48 часов слот и так возвращается
    всем остальным (§5 ТЗ) — держать после этого одного лишь автора запроса
    не за что. Иначе один пропущенный репетитором запрос запирал ученику урок
    до самого начала: перенести нельзя («уже есть запрос»), отменить через
    перенос тоже, и сделать он ничего не может.

    Репетитор такой запрос по-прежнему видит в своей очереди и может решить —
    занятость слота всё равно проверяется заново в момент решения.
    """
    now = now or timezone.now()
    return (
        lesson.reschedule_requests.filter(status=RequestStatus.PENDING)
        .filter(Q(hold_until__isnull=True) | Q(hold_until__gt=now))
        .first()
    )


def reschedule_options(lesson, now=None):
    """Слоты, на которые можно перенести этот урок. Две недели вперёд.

    Длительность и формат берутся у самого урока: переносится он, а не
    абстрактное занятие.
    """
    now = now or timezone.now()
    student_tz = timezone_of(lesson.student)
    date_from = now.astimezone(student_tz).date()
    return get_free_slots(
        lesson.student,
        date_from,
        date_from + RESCHEDULE_HORIZON,
        duration_minutes=lesson.duration_minutes,
        mode=lesson.mode,
        now=now,
        exclude_lesson=lesson,
        exclude_request=pending_request(lesson, now),
    )


@transaction.atomic
def request_move(lesson, starts_at_utc, comment="", now=None):
    """Запрос ученика на перенос урока. Слот держится 48 часов (§5 ТЗ).

    Проверки идут внутри транзакции и после блокировки календаря: между тем,
    как ученик увидел список слотов, и тем, как нажал кнопку, слот мог занять
    кто-то другой.
    """
    now = now or timezone.now()
    _lock_calendar()
    lesson = Lesson.objects.select_related("student").get(pk=lesson.pk)

    if not can_change_lesson(lesson, now):
        raise RescheduleError(
            _("Перенести урок можно не позже чем за сутки до начала.")
        )
    if pending_request(lesson, now) is not None:
        raise RescheduleError(_("По этому уроку уже есть запрос — ждём решения."))
    if starts_at_utc - now <= MIN_LEAD_TIME:
        raise RescheduleError(_("Записаться можно не раньше чем через сутки."))
    if not slot_is_free(
        starts_at_utc,
        lesson.duration_minutes,
        lesson.mode,
        exclude_lesson=lesson,
        now=now,
    ):
        raise SlotTaken(_("Это время уже занято. Выберите другое."))
    _check_change_limit(lesson.student)

    request = RescheduleRequest.objects.create(
        lesson=lesson,
        kind=RequestKind.MOVE,
        requested_starts_at_utc=starts_at_utc,
        student_comment=comment.strip(),
        hold_until=now + HOLD_TIME,
    )
    notify_tutor_about_reschedule(request)
    return request


@transaction.atomic
def cancel_by_student(lesson, comment="", now=None):
    """Отмена урока учеником. Применяется сразу, решения репетитора не ждёт (§5 ТЗ).

    Запись в RescheduleRequest всё равно заводится: репетитору уходит
    уведомление, а в очереди запросов остаётся след — кто и когда отменил.
    Статус у неё сразу «решён», в очередь ожидающих она не попадает.
    """
    now = now or timezone.now()
    # Первым, как и в остальных изменениях расписания: иначе одновременные
    # отмена и перенос ждут друг друга, и один из них падает.
    _lock_calendar()
    lesson = Lesson.objects.select_for_update().select_related("student").get(
        pk=lesson.pk
    )
    if not can_change_lesson(lesson, now):
        raise RescheduleError(
            _("Отменить урок можно не позже чем за сутки до начала.")
        )
    _check_change_limit(lesson.student)

    request = RescheduleRequest.objects.create(
        lesson=lesson,
        kind=RequestKind.CANCEL,
        student_comment=comment.strip(),
        status=RequestStatus.APPROVED,
        resolved_at=now,
    )
    cancel_lesson(lesson, by=Role.STUDENT, reason=comment.strip())
    notify_tutor_about_reschedule(request)
    return request


def _check_change_limit(student):
    """Отмены и запросы на перенос: каждая уходит репетитору уведомлением."""
    check_action_limit(
        ActionKind.LESSON_CHANGE,
        student.pk,
        _("Слишком много изменений за сутки. Напишите репетитору сообщением."),
    )


def can_undo_cancel(lesson, now=None):
    """Можно ли вернуть отменённый урок.

    Два условия из §5 ТЗ: до урока больше суток и слот никем не занят. Плюс
    третье, которого в ТЗ нет, но которое из него следует: вернуть можно
    только свою отмену. Урок, отменённый репетитором, ученик не воскрешает.
    """
    now = now or timezone.now()
    return (
        lesson.status == LessonStatus.CANCELLED
        and lesson.cancelled_by == Role.STUDENT
        and lesson.starts_at_utc - now > MIN_LEAD_TIME
        and not slot_is_taken(
            lesson.starts_at_utc,
            lesson.duration_minutes,
            exclude_lesson=lesson,
            now=now,
        )
    )


@transaction.atomic
def undo_cancel(lesson, now=None):
    """Вернуть отменённый урок обратно в расписание (§5 ТЗ).

    Проверка повторяется внутри транзакции: пока ученик решал, освободившийся
    слот мог занять кто-то другой.
    """
    now = now or timezone.now()
    _lock_calendar()
    lesson = Lesson.objects.select_for_update().select_related("student").get(
        pk=lesson.pk
    )
    if not can_undo_cancel(lesson, now):
        raise SlotTaken(
            _("Вернуть урок уже нельзя: время занято или до начала меньше суток.")
        )

    lesson.status = LessonStatus.PLANNED
    lesson.cancelled_by = ""
    lesson.cancel_reason = ""
    lesson.save(update_fields=["status", "cancelled_by", "cancel_reason"])
    return lesson


def get_lesson(student, lesson_id):
    """Урок этого ученика по номеру. Чужой не найдётся (§13 ТЗ).

    Номер приходит из кнопки в боте, а прислать можно любую: выборка всегда
    сужена по владельцу.
    """
    return Lesson.objects.filter(pk=lesson_id, student=student).first()


def get_reschedule_request(request_id):
    """Запрос на перенос по номеру. Нужен кнопкам репетитора в боте."""
    return (
        RescheduleRequest.objects.select_related("lesson", "lesson__student")
        .filter(pk=request_id)
        .first()
    )


def undoable_lessons(student, now=None):
    """Свои отменённые уроки, которые ещё можно вернуть (§5 ТЗ).

    В расписании их нет: там только запланированное. Но раз отмену разрешено
    отменять, до неё нужен путь — иначе кнопка есть, а попасть на неё неоткуда.
    """
    now = now or timezone.now()
    lessons = Lesson.objects.filter(
        student=student,
        status=LessonStatus.CANCELLED,
        cancelled_by=Role.STUDENT,
        starts_at_utc__gt=now + MIN_LEAD_TIME,
    ).order_by("starts_at_utc")
    return [lesson for lesson in lessons if can_undo_cancel(lesson, now)]


def pending_requests():
    """Очередь запросов, ждущих решения репетитора. Старые сверху."""
    return (
        RescheduleRequest.objects.filter(status=RequestStatus.PENDING)
        .select_related("lesson", "lesson__student")
        .order_by("created_at")
    )


@transaction.atomic
def resolve_reschedule(request, approved, tutor_comment="", now=None):
    """Решение репетитора по запросу: подтвердить или отклонить (§5 ТЗ).

    Подтверждение переноса — единственное место, где занятость слота
    проверяется второй раз. Между запросом и решением проходят часы, за это
    время слот мог уйти: удержание кончилось, а кто-то записался. Проверка
    идёт внутри транзакции, после блокировки календаря, — иначе два запроса
    на одно время подтвердились бы оба (§15 ТЗ).
    """
    now = now or timezone.now()
    _lock_calendar()
    request = (
        RescheduleRequest.objects.select_for_update()
        .select_related("lesson", "lesson__student")
        .get(pk=request.pk)
    )
    if request.status != RequestStatus.PENDING:
        raise RescheduleError(_("Этот запрос уже решён."))

    lesson = request.lesson
    # Отклонить можно что угодно — это и есть способ разобрать залежавшуюся
    # очередь. А вот подтверждать нечего, если урока в расписании больше нет
    # или просят на время, которое уже прошло. Запрос мог пролежать без
    # решения не один день: за это время урок успевают отменить, перенести
    # другим запросом или просто провести.
    if approved:
        if lesson.status != LessonStatus.PLANNED:
            raise RescheduleError(
                _("Урока уже нет в расписании: его отменили или перенесли.")
            )
        if (
            request.kind == RequestKind.MOVE
            and request.requested_starts_at_utc <= now
        ):
            raise RescheduleError(
                _("Это время уже прошло — перенести на него нельзя.")
            )

    if approved and request.kind == RequestKind.MOVE:
        if not slot_is_free(
            request.requested_starts_at_utc,
            lesson.duration_minutes,
            lesson.mode,
            exclude_lesson=lesson,
            # Чужие удержания решению репетитора не помеха: они прячут слот
            # от учеников, а занять его может только настоящий урок.
            ignore_holds=True,
            now=now,
        ):
            raise SlotTaken(
                _("Это время уже занято — перенести урок сюда не получится.")
            )
        _move_lesson(lesson, request.requested_starts_at_utc)
    elif approved and request.kind == RequestKind.CANCEL:
        # Отмены ученика решаются сами и сюда не приходят. Ветка нужна на
        # случай, если запрос на отмену заведут руками в админке.
        cancel_lesson(lesson, by=Role.STUDENT, reason=request.student_comment)

    request.status = (
        RequestStatus.APPROVED if approved else RequestStatus.REJECTED
    )
    request.tutor_comment = tutor_comment.strip()
    request.resolved_at = now
    # Решение принято — держать слот больше не за чем.
    request.hold_until = None
    request.save(
        update_fields=["status", "tutor_comment", "resolved_at", "hold_until"]
    )
    notify_student_about_reschedule(request)
    return request


def _move_lesson(lesson, starts_at_utc):
    """Старый урок — в «перенесён», на новое время — новый урок.

    У нового урока серии нет: дата по серии остаётся за старым, и ночная
    генерация по ней видит, что этот день уже отработан, и второй раз урок
    не создаёт (§5 ТЗ). Домашки переезжают вместе с уроком — они заданы
    к занятию, а не ко времени в календаре.
    """
    new_lesson = Lesson.objects.create(
        student=lesson.student,
        starts_at_utc=starts_at_utc,
        duration_minutes=lesson.duration_minutes,
        mode=lesson.mode,
        location_override=lesson.location_override,
    )
    lesson.homeworks.update(lesson=new_lesson)
    lesson.status = LessonStatus.MOVED
    lesson.save(update_fields=["status"])
    _close_pending_requests(lesson)
    return new_lesson


def tutor_local_date(moment):
    """Дата, на которую этот момент попадает в календаре репетитора."""
    return moment.astimezone(ZoneInfo(tutor_timezone())).date()


def tutor_day_bounds(day):
    """Границы суток репетитора в UTC: с полуночи до полуночи его времени."""
    tz = tutor_timezone()
    return (
        local_to_utc(day, time.min, tz),
        local_to_utc(day + timedelta(days=1), time.min, tz),
    )


def tutor_week_bounds(day):
    """Границы недели, в которую попадает дата: с понедельника по воскресенье."""
    monday = day - timedelta(days=day.weekday())
    starts_from, _ = tutor_day_bounds(monday)
    _, starts_until = tutor_day_bounds(monday + timedelta(days=6))
    return starts_from, starts_until


def planned_lessons_between(starts_from, starts_until):
    """Запланированные уроки всех учеников в промежутке."""
    return (
        Lesson.objects.filter(
            status=LessonStatus.PLANNED,
            starts_at_utc__gte=starts_from,
            starts_at_utc__lt=starts_until,
        )
        .select_related("student")
        .order_by("starts_at_utc")
    )


@transaction.atomic
def cancel_lessons_between(starts_from, starts_until, reason=""):
    """Отменить все запланированные уроки в промежутке. Возвращает сколько.

    Каждый урок отменяется через cancel_lesson: вместе со статусом ученику
    уходит уведомление, молча отменять нельзя (§5 и §10 ТЗ).
    """
    cancelled = 0
    for lesson in planned_lessons_between(starts_from, starts_until):
        cancel_lesson(lesson, by=Role.TUTOR, reason=reason)
        cancelled += 1
    return cancelled


def cancel_day(day, reason=""):
    """Отменить весь день целиком. День считается по календарю репетитора."""
    return cancel_lessons_between(*tutor_day_bounds(day), reason)


def cancel_week(day, reason=""):
    """Отменить неделю, в которую попадает эта дата."""
    return cancel_lessons_between(*tutor_week_bounds(day), reason)


# --- Календарь репетитора. §16 ТЗ ---------------------------------------------

# Сетка недели рисуется с этого часа по этот. Границы раздвигаются под окна и
# уроки, которые вылезли наружу, но не сжимаются: сетка в три строки выглядит
# как поломанная вёрстка, а не как пустой день.
CALENDAR_HOUR_FROM = 8
CALENDAR_HOUR_TO = 22
# Клетка, по которой кликают в пустое место. Шаг тот же, что у нарезки
# свободных слотов: ставить урок на 17:07 всё равно некуда.
CALENDAR_STEP = 30

# Формат времени для поля «дата и время» в браузере: им подписаны ссылки на
# «поставить урок сюда». Он один и тот же во всех браузерах и локали не
# подчиняется, поэтому и собираем его руками. То же значение читает форма
# нового урока (core.forms.DATETIME_LOCAL) — оно одно на оба конца.
CALENDAR_AT = "%Y-%m-%dT%H:%M"


@dataclass(frozen=True)
class CalendarBox:
    """Где стоит прямоугольник в колонке дня: проценты от её высоты, строками.

    Строками, а не числами, нарочно. Дробь в шаблоне печатается по локали, и
    в русской это «12,5»; CSS такую запись не понимает и молча выбрасывает
    правило целиком — плашка уезжает в угол, а причину искать долго.
    """

    top: str
    height: str


@dataclass(frozen=True)
class CalendarLesson:
    """Урок в сетке недели: сам урок и его место в колонке дня."""

    lesson: object
    box: CalendarBox


@dataclass(frozen=True)
class CalendarWindow:
    """Окно доступности — фон под уроками. §16 ТЗ."""

    box: CalendarBox
    mode: str
    location: str
    is_extra: bool


@dataclass(frozen=True)
class CalendarCell:
    """Пустое место в сетке: по клику сюда ставят урок."""

    at: str  # «2026-09-11T14:30» — ровно то, что понимает поле datetime-local
    label: str


@dataclass(frozen=True)
class CalendarDay:
    """Один день недельной сетки."""

    date: date
    lessons: list
    windows: list
    cells: list
    is_closed: bool
    is_today: bool


@dataclass(frozen=True)
class CalendarWeek:
    """Неделя по часам. Дни и часы — в календаре репетитора."""

    monday: date
    days: list
    hours: list  # подписи линейки слева: 8, 9, … 21
    today: date

    @property
    def sunday(self):
        return self.monday + timedelta(days=6)

    @property
    def prev(self):
        return self.monday - timedelta(days=7)

    @property
    def next(self):
        return self.monday + timedelta(days=7)


@dataclass(frozen=True)
class MonthDay:
    """Клетка месяца. Уроки нужны ей только на точки-индикаторы."""

    date: date
    lessons: list
    is_closed: bool
    is_today: bool
    in_month: bool


@dataclass(frozen=True)
class CalendarMonth:
    """Месяц сеткой: целые недели по семь дней, с хвостами соседних месяцев."""

    first: date  # первое число месяца, по нему подписывают заголовок
    weeks: list
    today: date

    @property
    def prev(self):
        return (self.first - timedelta(days=1)).replace(day=1)

    @property
    def next(self):
        # 31 день от первого числа — это всегда следующий месяц, каким бы
        # длинным ни был текущий.
        return (self.first + timedelta(days=31)).replace(day=1)


def _minutes(moment):
    """Минуты от полуночи. Принимает и time, и datetime."""
    return moment.hour * 60 + moment.minute


def _calendar_lessons(date_from, date_to):
    """Уроки этих дней, разложенные по календарю репетитора: {дата: [уроки]}.

    Перенесённые не показываем: на их месте в сетке стоит новый урок, и две
    плашки об одном занятии только путают — ровно так же устроен список
    прошедших уроков у ученика.
    """
    tz = ZoneInfo(tutor_timezone())
    starts_from, _ = tutor_day_bounds(date_from)
    _, starts_until = tutor_day_bounds(date_to)

    by_date = {}
    lessons = (
        Lesson.objects.filter(
            starts_at_utc__gte=starts_from, starts_at_utc__lt=starts_until
        )
        .exclude(status=LessonStatus.MOVED)
        .select_related("student")
        .order_by("starts_at_utc")
    )
    for lesson in lessons:
        local_date = lesson.starts_at_utc.astimezone(tz).date()
        by_date.setdefault(local_date, []).append(lesson)
    return by_date


def _calendar_span(windows_by_date, lessons_by_date):
    """Границы сетки в минутах от полуночи, округлённые до целых часов.

    Сетка начинается с обычного рабочего часа, но раздвигается, если на неделе
    есть окно или урок раньше или позже: спрятать занятие за краем сетки
    хуже, чем показать лишнюю пустую строку.
    """
    tz = ZoneInfo(tutor_timezone())
    first = CALENDAR_HOUR_FROM * 60
    last = CALENDAR_HOUR_TO * 60

    for windows in windows_by_date.values():
        for window in windows:
            start, end = _minutes(window.time_from), _minutes(window.time_to)
            if end <= start:
                continue  # окно задом наперёд; на него жалуется нарезка слотов
            first = min(first, start)
            last = max(last, end)

    for lessons in lessons_by_date.values():
        for lesson in lessons:
            start = _minutes(lesson.starts_at_utc.astimezone(tz))
            first = min(first, start)
            # Урок, который тянется за полночь, обрезаем по концу суток:
            # продолжение ему рисовать негде, а растягивать сетку на лишние
            # часы из-за него не за что.
            last = max(last, min(start + lesson.duration_minutes, 24 * 60))

    # Целые часы: линейка слева подписана часами, и половинки ей не нужны.
    first = max(first // 60 * 60, 0)
    last = min(-(-last // 60) * 60, 24 * 60)
    return first, last


def _calendar_box(start_minutes, end_minutes, span_from, span_to):
    """Прямоугольник в процентах от высоты колонки. Обрезается по краям сетки."""
    span = span_to - span_from
    top = min(max(start_minutes, span_from), span_to)
    bottom = min(max(end_minutes, span_from), span_to)
    return CalendarBox(
        top=f"{(top - span_from) * 100 / span:.4f}",
        height=f"{max(bottom - top, 0) * 100 / span:.4f}",
    )


def _calendar_cells(day, span_from, span_to):
    """Пустые клетки дня — то, по чему кликают, чтобы поставить урок."""
    cells = []
    for start in range(span_from, span_to, CALENDAR_STEP):
        at = datetime.combine(day, time(start // 60, start % 60))
        cells.append(CalendarCell(at=at.strftime(CALENDAR_AT), label=f"{at:%H:%M}"))
    return cells


def tutor_calendar_week(anchor=None, now=None):
    """Неделя по часам: уроки, окна доступности и пустые места. §16 ТЗ.

    Считается в поясе репетитора: окна заданы его временем, и день у него свой
    (§15 ТЗ). Раскладку отдаём готовой — процентами от высоты колонки, чтобы
    шаблону не приходилось считать ничего самому.
    """
    now = now or timezone.now()
    tz = ZoneInfo(tutor_timezone())
    today = now.astimezone(tz).date()
    anchor = anchor or today
    monday = anchor - timedelta(days=anchor.weekday())
    sunday = monday + timedelta(days=6)

    windows_by_date = _windows_by_date(monday, sunday)
    lessons_by_date = _calendar_lessons(monday, sunday)
    closed = _closed_dates(monday, sunday)
    span_from, span_to = _calendar_span(windows_by_date, lessons_by_date)

    days = []
    for day in _days_between(monday, sunday):
        lessons = []
        for lesson in lessons_by_date.get(day, []):
            start = _minutes(lesson.starts_at_utc.astimezone(tz))
            lessons.append(
                CalendarLesson(
                    lesson=lesson,
                    box=_calendar_box(
                        start, start + lesson.duration_minutes, span_from, span_to
                    ),
                )
            )
        windows = [
            CalendarWindow(
                box=_calendar_box(
                    _minutes(window.time_from),
                    _minutes(window.time_to),
                    span_from,
                    span_to,
                ),
                mode=window.mode,
                location=window.location,
                is_extra=window.is_extra,
            )
            for window in windows_by_date.get(day, [])
            if _minutes(window.time_to) > _minutes(window.time_from)
        ]
        days.append(
            CalendarDay(
                date=day,
                lessons=lessons,
                windows=windows,
                cells=_calendar_cells(day, span_from, span_to),
                is_closed=day in closed,
                is_today=day == today,
            )
        )

    return CalendarWeek(
        monday=monday,
        days=days,
        hours=list(range(span_from // 60, span_to // 60)),
        today=today,
    )


def tutor_calendar_month(anchor=None, now=None):
    """Месяц сеткой: в клетке — точки по числу уроков. §16 ТЗ.

    Месяц отвечает на вопрос «когда я занят», а не «чем именно»: подробности
    лежат в неделе, и клетка ведёт туда же.
    """
    now = now or timezone.now()
    today = now.astimezone(ZoneInfo(tutor_timezone())).date()
    anchor = anchor or today
    first = anchor.replace(day=1)
    last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)

    # Сетка всегда целыми неделями: месяц начинается с понедельника своей
    # первой недели и кончается воскресеньем последней.
    grid_from = first - timedelta(days=first.weekday())
    grid_to = last + timedelta(days=6 - last.weekday())

    lessons_by_date = _calendar_lessons(grid_from, grid_to)
    closed = _closed_dates(grid_from, grid_to)

    weeks = []
    for day in _days_between(grid_from, grid_to):
        if day.weekday() == 0:
            weeks.append([])
        weeks[-1].append(
            MonthDay(
                date=day,
                lessons=lessons_by_date.get(day, []),
                is_closed=day in closed,
                is_today=day == today,
                in_month=day.month == first.month,
            )
        )

    return CalendarMonth(first=first, weeks=weeks, today=today)


def get_any_lesson(pk):
    """Урок по номеру для кабинета репетитора: любого ученика, любого статуса.

    Отдельно от get_lesson: тот сужает выборку по владельцу, потому что его
    зовёт ученик (§13 ТЗ). Здесь владелец — сам репетитор, и фильтровать
    нечего: уроки в базе все его.
    """
    return (
        Lesson.objects.filter(pk=pk)
        .select_related("student", "student__student_profile")
        .first()
    )


def save_lesson_notes(lesson, notes):
    """Заметки после урока. Ученик их не видит (§3 ТЗ)."""
    lesson.tutor_notes = notes.strip()
    lesson.save(update_fields=["tutor_notes"])
    return lesson


@transaction.atomic
def create_lesson(student, starts_at_utc, duration_minutes, mode, location="", now=None):
    """Поставить урок с календаря репетитора. §16 ТЗ.

    Занятость проверяется здесь же, внутри транзакции и под блокировкой
    календаря: между тем, как репетитор увидел пустое место, и тем, как он
    нажал «Поставить», это место мог занять подтверждённый перенос (§15 ТЗ).

    Проверка мягкая — только чужие уроки и удерживаемые слоты, без окон
    доступности. Окна описывают, когда репетитор готов работать вообще; если
    он ставит урок руками на воскресный вечер, значит, так и решил.
    """
    now = now or timezone.now()
    _lock_calendar()
    if starts_at_utc <= now:
        raise RescheduleError(_("Это время уже прошло."))
    if slot_is_taken(starts_at_utc, duration_minutes, now=now):
        raise SlotTaken(_("В это время уже стоит другой урок."))

    return Lesson.objects.create(
        student=student,
        starts_at_utc=starts_at_utc,
        duration_minutes=duration_minutes,
        mode=mode,
        location_override=location.strip(),
    )


@transaction.atomic
def move_lesson_by_tutor(lesson, starts_at_utc, now=None):
    """Перенести урок решением репетитора. Возвращает новый урок. §16 ТЗ.

    Не то же самое, что решение по запросу ученика: там репетитор отвечает
    на просьбу, здесь двигает сам. Общая у них только механика переезда —
    _move_lesson, — и проверка занятости под блокировкой календаря.

    Ученику уходит уведомление: у него на старый час могли быть свои планы,
    и узнать о переносе из расписания задним числом — плохая новость дважды
    (§10 ТЗ).
    """
    now = now or timezone.now()
    _lock_calendar()
    lesson = Lesson.objects.select_for_update().select_related("student").get(
        pk=lesson.pk
    )
    if lesson.status != LessonStatus.PLANNED:
        raise RescheduleError(
            _("Урока уже нет в расписании: его провели, отменили или перенесли.")
        )
    if starts_at_utc <= now:
        raise RescheduleError(_("Это время уже прошло."))
    if slot_is_taken(
        starts_at_utc, lesson.duration_minutes, exclude_lesson=lesson, now=now
    ):
        raise SlotTaken(_("В это время уже стоит другой урок."))

    text = notifications.lesson_moved(lesson.student, lesson, starts_at_utc)
    new_lesson = _move_lesson(lesson, starts_at_utc)
    enqueue(
        lesson.student,
        NotificationKind.LESSON_MOVED,
        f"lesson-moved:{new_lesson.pk}",
        text,
        link=_cabinet_link(lesson.student, "lesson", new_lesson.pk),
    )
    return new_lesson


# --- Расписание репетитора: окна и исключения. §16 ТЗ --------------------------

# Насколько вперёд показываем, что получилось из окон. Горизонт тот же, что у
# выбора слота при переносе: дальше ученик всё равно не записывается.
AVAILABILITY_PREVIEW = RESCHEDULE_HORIZON


class _Viewer(NamedTuple):
    """Заглушка вместо ученика для расчёта слотов.

    get_free_slots берёт от того, кому считает, только часовой пояс — всё
    остальное ему передают явно. Репетитору нужны те же слоты, но в его
    календаре, и заводить ради этого фальшивого ученика в базе незачем.
    """

    timezone: str


@dataclass(frozen=True)
class WeekdayWindows:
    """Один день шаблона недели. Пустой день — тоже строка: в него добавляют."""

    weekday: int
    title: str
    windows: list


@dataclass(frozen=True)
class PreviewDay:
    """Один день в предпросмотре свободного времени."""

    date: date
    slots: list


@dataclass(frozen=True)
class PreviewGroup:
    """Слоты для одной привычки заниматься: столько-то минут в таком формате.

    Ученики с одинаковой длительностью и форматом видят одно и то же, поэтому
    считаем на всех сразу, а имена показываем, чтобы было понятно, про кого
    этот столбец.
    """

    duration_minutes: int
    mode: str
    students: list
    days: list

    @property
    def mode_display(self):
        """Формат словами: в шаблон mode приходит строкой из choices."""
        return Mode(self.mode).label


@dataclass(frozen=True)
class SlotChange:
    """Что стало со свободными слотами после правки расписания. §16 ТЗ."""

    appeared: list
    disappeared: list

    def __bool__(self):
        return bool(self.appeared or self.disappeared)


def week_template():
    """Окна недели, разложенные по дням. §16 ТЗ."""
    by_weekday = {}
    for window in Availability.objects.all():
        by_weekday.setdefault(window.weekday, []).append(window)
    return [
        WeekdayWindows(weekday=value, title=label, windows=by_weekday.get(value, []))
        for value, label in Weekday.choices
    ]


def upcoming_exceptions(now=None):
    """Исключения от сегодняшнего дня вперёд.

    Прошедшие не показываем: они уже ни на что не влияют, а список ими
    зарастает быстрее всего остального.
    """
    today = tutor_local_date(now or timezone.now())
    return AvailabilityException.objects.filter(date__gte=today).order_by(
        "date", "time_from"
    )


def get_window(pk):
    """Окно недели по номеру. Нет такого — None."""
    return Availability.objects.filter(pk=pk).first()


def get_exception(pk):
    """Исключение по номеру. Нет такого — None."""
    return AvailabilityException.objects.filter(pk=pk).first()


def delete_window(window):
    """Убрать окно недели.

    Уроки, которые в нём уже стоят, не трогаем: окно говорит, когда можно
    записаться, а поставленное занятие — это отдельная договорённость. Если
    убрать окно нужно вместе с уроками, уроки отменяются отдельно (§5 ТЗ).
    """
    window.delete()


def delete_exception(exception):
    """Убрать исключение: день снова считается по шаблону недели."""
    exception.delete()


def _slot_audience():
    """Кому какие слоты считать: {(длительность, формат): [ученики]}.

    Свободное время одно на всех, а нарезка у каждого своя: занятие в 90
    минут влезает не везде, куда влезает короткое, а очное окно не подходит
    тому, кто занимается онлайн. Поэтому группируем по сочетаниям, а не по
    людям: считать двух одинаковых учеников по отдельности незачем.

    Длительности собираем одним запросом на весь список, а не по запросу на
    ученика: тот же приём, что в students_overview.
    """
    durations = {}
    for series in LessonSeries.objects.filter(is_active=True).order_by("pk"):
        durations.setdefault(series.student_id, series.duration_minutes)

    audience = {}
    for student in active_students().select_related("student_profile"):
        key = (
            durations.get(student.pk, Duration.SHORT),
            default_lesson_mode(student),
        )
        audience.setdefault(key, []).append(student)

    # Учеников ещё нет — считаем по обычному короткому онлайну: проверить
    # глазами, что получилось из окон, нужно и до первого ученика.
    return audience or {(Duration.SHORT, Mode.ONLINE): []}


def _free_slots_map(now, audience, horizon=AVAILABILITY_PREVIEW):
    """Всё свободное время: {(момент UTC, длительность, формат): слот}.

    Ключ — по UTC, потому что по нему слоты сравниваются между собой, а сам
    слот уже в поясе репетитора, потому что его показывают ему.
    """
    viewer = _Viewer(timezone=tutor_timezone())
    date_from = now.astimezone(ZoneInfo(viewer.timezone)).date()
    date_to = date_from + horizon

    found = {}
    for duration, mode in audience:
        for slot in get_free_slots(
            viewer,
            date_from,
            date_to,
            duration_minutes=duration,
            mode=mode,
            now=now,
        ):
            found[(slot.starts_at.astimezone(UTC), duration, mode)] = slot
    return found


def free_slot_preview(now=None, horizon=AVAILABILITY_PREVIEW):
    """Свободные слоты, какими их сейчас видят ученики. §5 и §16 ТЗ.

    Это не отдельный расчёт «для показа»: слоты берутся той же функцией
    get_free_slots, которой они достаются ученику в кабинете и в боте.
    Разойтись ответам нельзя — иначе предпросмотр врёт (§2 ТЗ).
    """
    now = now or timezone.now()
    audience = _slot_audience()
    found = _free_slots_map(now, audience, horizon)

    groups = []
    for (duration, mode), students in sorted(audience.items()):
        by_day = {}
        for (_, slot_duration, slot_mode), slot in found.items():
            if (slot_duration, slot_mode) == (duration, mode):
                by_day.setdefault(slot.starts_at.date(), []).append(slot)
        groups.append(
            PreviewGroup(
                duration_minutes=duration,
                mode=mode,
                students=students,
                days=[
                    PreviewDay(
                        date=day,
                        slots=sorted(slots, key=lambda slot: slot.starts_at),
                    )
                    for day, slots in sorted(by_day.items())
                ],
            )
        )
    return groups


def apply_schedule_change(change, now=None):
    """Сделать правку расписания и посчитать, что стало со слотами. §16 ТЗ.

    `change` — то, что правит окна или исключения: сохранение формы, удаление.
    Возвращается только разница в слотах: она и есть ответ на вопрос «что я
    сейчас сделал», а результат самой правки никому не нужен.

    Оба снимка считаются по одному и тому же `now`. Иначе между ними уехала
    бы граница «не ближе чем через сутки», и в списке появившихся оказался бы
    слот, которого никто не добавлял (§5 ТЗ).

    Состав учеников правка окон не меняет, поэтому он тоже считается один раз
    на оба снимка.
    """
    now = now or timezone.now()
    audience = _slot_audience()
    before = _free_slots_map(now, audience)
    change()
    after = _free_slots_map(now, audience)

    def by_time(slot):
        return (slot.starts_at, slot.duration_minutes, slot.mode)

    return SlotChange(
        appeared=sorted(
            (after[key] for key in after.keys() - before.keys()), key=by_time
        ),
        disappeared=sorted(
            (before[key] for key in before.keys() - after.keys()), key=by_time
        ),
    )


# --- Очередь уведомлений. §10 ТЗ ---------------------------------------------

# Правила, а не настройки.
NOTIFY_AHEAD = timedelta(hours=24)  # за сколько напоминаем об уроке и о сроке
NOTIFY_SOON = timedelta(hours=1)  # и когда напоминаем второй раз, со ссылкой
REVIEW_AFTER_LESSONS = 5  # после какого урока предлагаем оставить отзыв

# Паузы между попытками. Короткий сбой пережидаем минутами, длинный — часами:
# телеграм бывает недоступен полдня, и напоминание не должно из-за этого пропасть.
RETRY_DELAYS = tuple(timedelta(minutes=minutes) for minutes in (1, 5, 15, 60))
# Четыре паузы выше и дальше раз в час: вместе около суток.
MAX_ATTEMPTS = 27
BATCH = 50  # сколько уведомлений разбираем за один заход

# Сколько времени уведомление считается «в работе». Взяли его из очереди —
# и на этот срок прячем от других заходов: соседний заход не должен отправить
# то же самое, пока мы ждём ответа телеграма. Срок с запасом к таймауту
# запроса (core/telegram.TIMEOUT — 10 секунд).
SEND_LEASE = timedelta(minutes=1)

# Потолок на один заход разбора. Cron будит команду каждые пять минут, и заход
# обязан закончиться раньше следующего: недоступный телеграм отвечает по
# таймауту, полсотни уведомлений подряд — это больше восьми минут, и заходы
# начали бы накладываться друг на друга. Что не успели — уйдёт следующим.
DELIVER_BUDGET = timedelta(minutes=2)

# Сводка репетитору — в 8:00 его времени (§10 ТЗ). Верхняя граница нужна на
# случай, если контейнер весь день лежал: сводка на день, присланная вечером,
# бесполезна, и лучше её пропустить, чем разбудить ночью.
DIGEST_FROM = time(8, 0)
DIGEST_UNTIL = time(12, 0)


def _cabinet_link(user, url_name, *args):
    """Адрес страницы кабинета на языке получателя.

    Адреса кабинета живут под языковым префиксом, а уведомление готовится
    заранее и вне запроса — язык приходится включать самим.
    """
    with translation.override(user.language):
        return reverse(url_name, args=args)


def enqueue(user, kind, key, text, link="", send_after=None):
    """Положить событие в очередь. Возвращает Notification или None.

    `key` — защита от дублей: одно событие, один ключ, вторая попытка молча
    ничего не делает. Без него напоминание об уроке уходило бы каждые пять
    минут, потому что задача разбора видит один и тот же урок снова и снова.
    """
    if user is None or not text or not text.strip():
        return None

    notification, created = Notification.objects.get_or_create(
        key=key,
        defaults={
            "user": user,
            "kind": kind,
            "text": text.strip(),
            "link": link,
            "send_after": send_after or timezone.now(),
        },
    )
    return notification if created else None


def _show_in_cabinet(user, kind, text):
    """Плашка в кабинете, минуя Telegram: событие касается его самого."""
    return Notification.objects.create(
        user=user,
        kind=kind,
        key=f"{kind}:{user.pk}:{timezone.now().isoformat()}",
        text=text,
        link=_cabinet_link(user, "profile"),
        status=NotificationStatus.CABINET,
        send_after=timezone.now(),
    )


# --- События, у которых пока нет своего экрана -------------------------------
# Переносы делаются на шаге 8; когда там появятся создание запроса и решение
# репетитора, они позовут эти две функции — больше ничего писать не придётся.


def notify_tutor_about_reschedule(request):
    """Репетитору: ученик просит перенести или отменить урок."""
    tutor = get_tutor()
    if tutor is None:
        return None
    return enqueue(
        tutor,
        NotificationKind.RESCHEDULE_REQUEST,
        f"reschedule:{request.pk}",
        notifications.reschedule_request(tutor, request),
    )


def notify_student_about_reschedule(request):
    """Ученику: репетитор подтвердил перенос или отклонил его."""
    student = request.lesson.student
    return enqueue(
        student,
        NotificationKind.RESCHEDULE_RESOLVED,
        f"reschedule-resolved:{request.pk}",
        notifications.reschedule_resolved(student, request),
        link=_cabinet_link(student, "schedule"),
    )


def notify_student_about_review_invite(student):
    """Ученику: предложение оставить отзыв. Один раз за всё время.

    Отзыв уже есть — молчим: просить второй раз некрасиво, а ключ уведомления
    всё равно не даст прислать это дважды.
    """
    if Review.objects.filter(student=student).exists():
        return None
    return enqueue(
        student,
        NotificationKind.REVIEW_INVITE,
        f"review-invite:{student.pk}",
        notifications.review_invite(student),
        link=_cabinet_link(student, "review"),
    )


# --- События по времени: их некому породить, кроме задачи по расписанию -------


def enqueue_due_reminders(now=None):
    """Поставить в очередь всё, чему подошло время. Зовётся каждые пять минут.

    Ставим, а не отправляем: отправкой занята одна функция на весь проект —
    deliver_pending. Возвращает, сколько записей добавилось.
    """
    now = now or timezone.now()
    return (
        _enqueue_lesson_reminders(now)
        + _enqueue_homework_reminders(now)
        + _enqueue_daily_digest(now)
    )


def _enqueue_lesson_reminders(now):
    """Напоминания об уроке: за сутки и ещё раз за час, со ссылкой (§10 ТЗ).

    Ключи у них разные, поэтому урок получает оба напоминания, а не одно.
    Урок, назначенный за полчаса до начала, получит только «через час» —
    напоминать о нём «за сутки» уже поздно и незачем.
    """
    lessons = (
        Lesson.objects.filter(
            status=LessonStatus.PLANNED,
            starts_at_utc__gt=now,
            starts_at_utc__lte=now + NOTIFY_AHEAD,
        )
        .select_related("student", "student__student_profile")
        .order_by("starts_at_utc")
    )

    created = 0
    for lesson in lessons:
        if lesson.starts_at_utc - now <= NOTIFY_SOON:
            added = enqueue(
                lesson.student,
                NotificationKind.LESSON_SOON,
                f"lesson-soon:{lesson.pk}",
                notifications.lesson_soon(
                    lesson.student, lesson, lesson_location(lesson)
                ),
                link=_cabinet_link(lesson.student, "lesson", lesson.pk),
            )
        else:
            added = enqueue(
                lesson.student,
                NotificationKind.LESSON_TOMORROW,
                f"lesson-24h:{lesson.pk}",
                notifications.lesson_tomorrow(lesson.student, lesson),
                link=_cabinet_link(lesson.student, "lesson", lesson.pk),
            )
        created += bool(added)
    return created


def _enqueue_homework_reminders(now):
    """За сутки до срока — тем, кто ещё не сдал работу (§10 ТЗ)."""
    homeworks = (
        Homework.objects.filter(
            due_at_utc__gt=now,
            due_at_utc__lte=now + NOTIFY_AHEAD,
            lesson__student__is_archived=False,
        )
        .select_related("lesson", "lesson__student")
        .prefetch_related("messages__author")
    )

    created = 0
    for homework in homeworks:
        submitted, _checked = _homework_state(homework)
        if submitted:
            continue
        created += bool(
            enqueue(
                homework.lesson.student,
                NotificationKind.HOMEWORK_DUE,
                f"homework-due:{homework.pk}",
                notifications.homework_due(homework.lesson.student, homework),
                link=_cabinet_link(homework.lesson.student, "homework", homework.pk),
            )
        )
    return created


def _enqueue_daily_digest(now):
    """Сводка репетитору на день: уроки и кто не сдал домашку.

    Утро считаем по часам репетитора, а не по часам контейнера: сервер стоит
    в UTC, а живёт репетитор в Буэнос-Айресе, и «в 8:00» из crontab означало
    бы для него пять утра (§15 ТЗ).
    """
    tutor = get_tutor()
    if tutor is None:
        return 0

    local = now.astimezone(timezone_of(tutor))
    if not DIGEST_FROM <= local.time() < DIGEST_UNTIL:
        return 0

    key = f"digest:{local.date():%Y-%m-%d}"
    if Notification.objects.filter(key=key).exists():
        # Сводку уже собирали сегодня. Выходим до запросов: собирать её заново
        # ради того, чтобы enqueue выбросил результат, — лишняя работа каждые
        # пять минут всё утро.
        return 0

    today = tutor_schedule(days=1, now=now)[0]
    return bool(
        enqueue(
            tutor,
            NotificationKind.DAILY_DIGEST,
            key,
            notifications.daily_digest(tutor, today.lessons, _digest_debtors(now)),
        )
    )


def _digest_debtors(now):
    """Кто не сдал домашку: пары (имя ученика, срок) для текста сводки."""
    return [
        (card.lesson.student.full_name, card.homework.due_at_utc)
        for card in overdue_homework(now=now)
    ]


# --- Разбор очереди ----------------------------------------------------------


# Напоминания вперёд остальных: они одни опаздывают. Сообщения ученика подождут
# пять минут, а «урок через час» из хвоста длинной очереди придёт после урока.
DELIVERY_ORDER = Case(
    When(kind=NotificationKind.LESSON_SOON, then=Value(0)),
    When(
        kind__in=[NotificationKind.LESSON_TOMORROW, NotificationKind.HOMEWORK_DUE],
        then=Value(1),
    ),
    default=Value(2),
)


def deliver_pending(send, now=None, limit=BATCH, budget=DELIVER_BUDGET):
    """Разобрать очередь: отправить назревшее и пометить отправленное.

    `send(chat_id, text, buttons)` возвращает пустую строку, если ушло, иначе —
    текст ошибки. Так очередь ничего не знает про телеграм и проверяется без
    сети. `buttons` — список пар (подпись, callback_data), обычно пустой.

    Заход ограничен по времени: `budget` — сколько он готов потратить. Дальше
    останавливаемся, недоделанное разберёт следующий заход. Без потолка
    недоступный телеграм растягивает разбор на десятки минут, и заходы cron'а
    начинают накладываться друг на друга.

    Возвращает Counter: сколько ушло, сколько осталось плашкой в кабинете,
    сколько ждёт следующей попытки, сколько устарело и сколько не успели
    тронуть.
    """
    now = now or timezone.now()
    ids = list(
        Notification.objects.filter(
            status=NotificationStatus.PENDING, send_after__lte=now
        )
        .order_by(DELIVERY_ORDER, "send_after", "pk")
        .values_list("pk", flat=True)[:limit]
    )

    stats = Counter()
    started = monotonic()
    for number, pk in enumerate(ids):
        try:
            stats[_deliver_one(pk, send)] += 1
        except Exception:
            # Одно испорченное уведомление не должно ронять весь заход:
            # остальные ждут, а cron до следующего раза уже не вернётся.
            # Попытка ему зачтена, аренда держится — повторим следующим заходом.
            logger.exception("Уведомление %s: разбор сорвался", pk)
            stats["crashed"] += 1

        if monotonic() - started >= budget.total_seconds():
            stats["skipped"] = len(ids) - number - 1
            logger.warning(
                "Разбор очереди остановлен по времени, не тронуто: %s",
                stats["skipped"],
            )
            break
    return stats


def _buttons_for(notification):
    """Кнопки под уведомлением. Пока они есть только у запроса на перенос.

    Запрос могли решить, пока уведомление лежало в очереди, — тогда кнопки не
    нужны: нажимать их будет не на что, а текст всё равно стоит показать (§9 ТЗ).
    """
    if notification.kind != NotificationKind.RESCHEDULE_REQUEST:
        return ()

    request_id = notification.key.rsplit(":", 1)[-1]
    if not request_id.isdigit():
        return ()
    waiting = RescheduleRequest.objects.filter(
        pk=request_id, kind=RequestKind.MOVE, status=RequestStatus.PENDING
    ).exists()
    if not waiting:
        return ()
    return notifications.reschedule_buttons(notification.user, request_id)


# Уведомления, текст которых и есть сам ответ репетитора. Ученику они уходят
# целиком, вместе с текстом, — читать их второй раз в кабинете нечего.
THREAD_KINDS = frozenset(
    {NotificationKind.THREAD_REPLY, NotificationKind.HOMEWORK_CHECKED}
)


def _mark_delivered_thread_read(notification):
    """Ответ дошёл до чата — значит, ученик его уже видит.

    Экрана ленты у ученика в боте нет: ответ репетитора приходит ему обычным
    сообщением. Гасить плашку «есть непрочитанное» в кабинете после этого
    было некому, и она висела там вечно (§7 и §10 ТЗ). Здесь тот же вызов,
    что делает кабинет, когда ученик открывает ленту.

    Репетитора это правило не касается нарочно: его «Непрочитанные» — очередь
    работы, и снимается она ответом, а не доставкой уведомления.
    """
    if notification.kind not in THREAD_KINDS:
        return
    if notification.user.role == Role.TUTOR:
        return
    mark_thread_read(notification.user, notification.user)


def _is_stale(notification, now=None):
    """Напоминание опоздало: напоминать уже не о чем.

    Очередь пробует до суток, и «урок через час», пришедшее вечером после
    урока, хуже молчания. Остальные события («урок отменён», «вам ответили»)
    не устаревают: узнать о них поздно лучше, чем не узнать.
    """
    now = now or timezone.now()
    tail = notification.key.rsplit(":", 1)[-1]

    if notification.kind in (
        NotificationKind.LESSON_SOON,
        NotificationKind.LESSON_TOMORROW,
    ):
        return not Lesson.objects.filter(
            pk=tail, status=LessonStatus.PLANNED, starts_at_utc__gt=now
        ).exists()
    if notification.kind == NotificationKind.HOMEWORK_DUE:
        return not Homework.objects.filter(pk=tail, due_at_utc__gt=now).exists()
    if notification.kind == NotificationKind.DAILY_DIGEST:
        local = now.astimezone(timezone_of(notification.user))
        return tail != f"{local:%Y-%m-%d}" or local.time() >= DIGEST_UNTIL
    return False


def _deliver_one(pk, send):
    """Одно уведомление: взять из очереди, отправить, записать исход.

    Три шага, и средний — сетевой запрос — идёт вне транзакции. Раньше он был
    внутри: транзакция открывалась до запроса в телеграм и закрывалась после,
    то есть жила столько же, сколько ответ идёт по сети. Убей контейнер в этот
    момент — и транзакция откатится целиком, вместе с отметкой о попытке, хотя
    телеграм сообщение уже принял; следующий заход отправит его второй раз.
    Совсем это окно не закрыть (двухфазного коммита с телеграмом не бывает),
    но теперь оно длиной в одну короткую запись, а не в весь запрос.
    """
    notification = _take_from_queue(pk)
    if notification is None:
        return "skipped"
    if notification.status != NotificationStatus.PENDING:
        return notification.status

    chat_id = notification.user.telegram_id
    error = send(chat_id, notification.text, _buttons_for(notification))
    if getattr(error, "chat_gone", False):
        _forget_dead_chat(notification.user, chat_id)
    result = _record_result(notification, error)
    if result == "sent":
        _mark_delivered_thread_read(notification)
    return result


@transaction.atomic
def _take_from_queue(pk):
    """Забрать уведомление в работу. Возвращает Notification или None.

    Берём с блокировкой и с skip_locked: если очередь по недосмотру разбирают
    два процесса сразу, второй эту строку просто не увидит.

    Здесь же считаем попытку и отодвигаем send_after на срок аренды. Это то,
    что раньше делала за нас длинная транзакция: пока мы ждём телеграм,
    строка снова лежит в очереди со статусом «в очереди», и соседний заход
    без аренды спокойно отправил бы её повторно. Плюс уведомление, на котором
    контейнер умер, не крутится в очереди без конца: попытка ему зачтена, и
    после MAX_ATTEMPTS оно уходит в кабинет, как и любое другое.
    """
    notification = (
        Notification.objects.select_for_update(skip_locked=True)
        .filter(pk=pk, status=NotificationStatus.PENDING)
        .select_related("user")
        .first()
    )
    if notification is None:
        return None

    if _is_stale(notification):
        notification.status = NotificationStatus.FAILED
        notification.last_error = "Устарело: напоминать уже не о чем"
        notification.save(update_fields=["status", "last_error"])
        return notification

    if (
        notification.user.telegram_id is None
        or notification.attempts >= MAX_ATTEMPTS
    ):
        # Telegram не привязан — это не ошибка и не повод останавливать
        # очередь: событие человек увидит плашкой в кабинете (§10 ТЗ).
        notification.status = NotificationStatus.CABINET
        notification.save(update_fields=["status"])
        return notification

    notification.attempts += 1
    notification.send_after = timezone.now() + SEND_LEASE
    notification.save(update_fields=["attempts", "send_after"])
    return notification


def _forget_dead_chat(user, chat_id):
    """Чат закрыт для бота — отвязать его и сказать об этом в кабинете.

    Иначе человек считает, что уведомления идут, а они молча не доходят.
    """
    # Условие по chat_id — на случай, если за это время привязали новый чат.
    unlinked = User.objects.filter(pk=user.pk, telegram_id=chat_id).update(
        telegram_id=None, telegram_username=""
    )
    if not unlinked:
        return
    logger.warning("Пользователь %s закрыл чат с ботом, Telegram отвязан", user.pk)
    enqueue(
        user,
        NotificationKind.TELEGRAM_LOST,
        f"telegram-lost:{user.pk}:{int(timezone.now().timestamp())}",
        notifications.telegram_lost(user),
        link=_cabinet_link(user, "profile"),
    )


def _retry_delay(attempts):
    """Пауза после неудачной попытки с этим номером."""
    return RETRY_DELAYS[min(attempts, len(RETRY_DELAYS)) - 1]


@transaction.atomic
def _record_result(notification, error):
    """Записать исход отправки. Отдельная короткая транзакция, сразу после ответа.

    Не получилось совсем — уведомление не пропадает, а становится плашкой в
    кабинете: там человек его всё равно увидит.
    """
    notification.send_after = timezone.now()
    hopeless = getattr(error, "chat_gone", False) or getattr(error, "refused", False)

    if not error:
        notification.status = NotificationStatus.SENT
        notification.sent_at = timezone.now()
        notification.last_error = ""
        result = "sent"
    elif hopeless or notification.attempts >= MAX_ATTEMPTS:
        notification.status = NotificationStatus.CABINET
        notification.last_error = error[:500]
        logger.warning(
            "Уведомление %s осталось плашкой в кабинете: %s", notification.pk, error
        )
        result = "cabinet"
    else:
        notification.send_after += _retry_delay(notification.attempts)
        notification.last_error = error[:500]
        logger.warning(
            "Уведомление %s: попытка %s не удалась (%s)",
            notification.pk,
            notification.attempts,
            error,
        )
        result = "retry"

    notification.save(
        update_fields=["status", "sent_at", "last_error", "send_after"]
    )
    return result


# --- Сбои. §10 ТЗ -------------------------------------------------------------

# О разных сбоях пишем не больше пяти раз в час: если сломалось всё сразу,
# сотня сообщений не поможет. Полный список всё равно в логах.
FAILURES_PER_HOUR = 5
# Очередь разбирают раз в пять минут. Полчаса без движения — разбор стоит.
QUEUE_STUCK_AFTER = timedelta(minutes=30)


def report_failure(summary, signature="", now=None):
    """Сказать репетитору, что сайт или бот сломался. Возвращает Notification.

    `signature` — по чему узнаём тот же самый сбой: о нём пишем раз в час,
    сколько бы человек на него ни наткнулось.
    """
    now = now or timezone.now()
    tutor = get_tutor()
    if tutor is None:
        return None
    recent = Notification.objects.filter(
        kind=NotificationKind.SITE_ERROR, created_at__gte=now - timedelta(hours=1)
    ).count()
    if recent >= FAILURES_PER_HOUR:
        return None
    digest = sha256((signature or summary).encode()).hexdigest()[:16]
    return enqueue(
        tutor,
        NotificationKind.SITE_ERROR,
        f"failure:{digest}:{now:%Y%m%d%H}",
        notifications.site_failure(tutor, summary),
    )


def is_queue_stuck(now=None):
    """Очередь стоит: пора было отправлять полчаса назад, а никто не взялся."""
    now = now or timezone.now()
    return Notification.objects.filter(
        status=NotificationStatus.PENDING, send_after__lt=now - QUEUE_STUCK_AFTER
    ).exists()


# --- Плашки в кабинете -------------------------------------------------------


# Это репетитор и так видит на «Сегодня» своими блоками, вторая плашка о том же
# только мешает.
SHOWN_ON_TUTOR_HOME = (NotificationKind.NEW_MESSAGE, NotificationKind.DAILY_DIGEST)


def cabinet_notifications(user):
    """События, которые человек увидит плашками. Список, старые сверху.

    Только то, что не ушло в чат: Telegram не привязан или не отвечал. Остальное
    человек уже получил, и дублировать это в кабинете незачем (§10 ТЗ).
    """
    waiting = Notification.objects.filter(
        user=user, status=NotificationStatus.CABINET, seen_at__isnull=True
    ).select_related("user")
    if user.is_tutor:
        waiting = waiting.exclude(kind__in=SHOWN_ON_TUTOR_HOME)
    return [item for item in waiting.order_by("created_at") if not _is_stale(item)]


def mark_notifications_seen(user):
    """Погасить показанные плашки.

    Зовётся сразу после того, как главная кабинета их отрисовала: плашка —
    это «посмотрите», а не список задач, и висеть вечно она не должна.
    """
    Notification.objects.filter(
        user=user, status=NotificationStatus.CABINET, seen_at__isnull=True
    ).update(seen_at=timezone.now())
