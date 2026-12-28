from pathlib import Path

import environ

from config.guards import require_safe_settings

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, []),
    TRUST_PROXY_IP=(bool, False),
    DJANGO_BUILD=(bool, False),
)

env_file = BASE_DIR / ".env"
if env_file.exists():
    environ.Env.read_env(env_file)

SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")

INSTALLED_APPS = [
    # Перетаскивание порядка в админке. Ставим перед admin — так шаблоны
    # библиотеки перекрывают стандартные.
    "adminsortable2",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Статику отдаёт само приложение, а не сервер перед ним: так админка
    # выглядит одинаково локально, на проде и на любой новой машине, и ничего
    # не зависит от того, дописали ли в nginx location /static/.
    # Сразу после SecurityMiddleware — так велит документация whitenoise:
    # выше него только редирект на https, а всё остальное файлам не нужно.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "core.middleware.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Определяет язык: сначала префикс в URL, потом сессия, потом браузер.
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # Без неё X_FRAME_OPTIONS ниже — мёртвая настройка: заголовок ставит
    # именно эта мидлварь, а не сам параметр.
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Сразу после auth: дальше архивный пользователь — обычный гость.
    "core.middleware.ArchivedUserMiddleware",
    "core.middleware.KnownDeviceMiddleware",
    # После auth: смотрит на request.user. После locale: сравнивает имена
    # маршрутов, а они появляются только после разбора языкового префикса.
    "core.middleware.PasswordChangeRequiredMiddleware",
    # Тоже после auth: включает пояс пользователя, чтобы шаблоны рисовали
    # время в его часах, а не в UTC.
    "core.middleware.UserTimezoneMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": env.db("DATABASE_URL")}

# На сервере (DEBUG=0) с секретами из образца не запускаемся. DJANGO_BUILD
# ставит только Dockerfile на время сборки: настоящих секретов там нет.
if not DEBUG and not env("DJANGO_BUILD"):
    require_safe_settings(
        secret_key=SECRET_KEY,
        allowed_hosts=ALLOWED_HOSTS,
        db_password=DATABASES["default"]["PASSWORD"],
    )

# Свой User: логин по email, роль, язык и пояс. Менять этот параметр
# можно только на пустой базе — Django привязывает к нему миграции.
AUTH_USER_MODEL = "core.User"

# Куда уводит @login_required и куда возвращаемся после входа и выхода.
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "cabinet"
LOGOUT_REDIRECT_URL = "index"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        # §13 ТЗ: не меньше 8 символов.
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Сколько живёт ссылка «забыли пароль», которую присылает бот. Она одноразовая:
# после смены пароля перестаёт работать сама.
PASSWORD_RESET_TIMEOUT = 15 * 60

# Одноразовые сообщения держим в сессии на сервере. По умолчанию Django кладёт
# их в куку браузера, а среди них бывает только что выданный пароль ученика.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

LANGUAGE_CODE = "ru"
LANGUAGES = [
    ("ru", "Русский"),
    ("es", "Español"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = env("TIME_ZONE", default="UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Хранилище статики от whitenoise: файлы сжимаются и получают в имени отпечаток
# содержимого («base.7c2a1f.css»), поэтому их можно кэшировать в браузере
# навсегда — при правке файл получит новое имя.
#
# Отпечатки лежат в staticfiles/staticfiles.json, который делает collectstatic.
# Без него страницы с {% static %} упадут, поэтому collectstatic выполняется
# при сборке образа (см. Dockerfile) — руками его звать не нужно.
#
# При DEBUG=1 whitenoise берёт файлы прямо из приложений, мимо STATIC_ROOT:
# в разработке пересобирать статику после каждой правки не приходится.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Куки сессии и CSRF. На проде сайт живёт только по HTTPS, значит и куки
# должны ходить только по нему. В разработке DEBUG=1 и это послабление снято,
# иначе вход по http://localhost не работал бы.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"

# Работа за nginx с HTTPS. Шифрование снимает nginx, а сюда запрос приходит
# обычным HTTP, и о том, что снаружи был https, говорит заголовок. Без этой
# строки Django видит http, браузер присылает «Origin: https://…», и защита от
# CSRF отвечает 403 на каждую форму: и на вход, и на заявку.
#
# Доверять заголовку можно, только пока порт приложения закрыт от интернета:
# docker-compose.yml открывает его лишь на 127.0.0.1.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    # Проверку «сайт жив» спрашивают и изнутри сервера, по http.
    SECURE_REDIRECT_EXEMPT = [r"^health/$"]
    # Браузер запоминает «сюда только по https» на этот срок. Начинаем с часа:
    # сломается сертификат — людей не отрежет надолго. Через неделю спокойной
    # работы поднять до 31536000 (год).
    SECURE_HSTS_SECONDS = 3600
    # Поддомены и список preload — не для имени на duckdns.org: домен чужой.
    SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]

# Включается вместе с nginx, в docker-compose.prod.yml. Пока сайт слушает порт напрямую, X-Forwarded-For
# посетитель может подделать сам, и ограничение частоты входа обойдётся.
# Подробности — в core/ip.py.
TRUST_PROXY_IP = env("TRUST_PROXY_IP")

# Бот. Токен — секрет и живёт только в .env. Имя нужно, чтобы кабинет мог
# дать ссылку на чат, адрес сайта — чтобы бот открыл кабинет кнопкой Mini App
# (Telegram принимает там только https, на localhost кнопка станет обычной).
TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN", default="")
TELEGRAM_BOT_USERNAME = env("TELEGRAM_BOT_USERNAME", default="")
SITE_URL = env("SITE_URL", default="http://localhost:8000")

# Что знает только владелец сайта, для политики конфиденциальности. Адрес
# оператора требует закон 25.326 (ст. 6), на странице город, полный по запросу. Пока хоть что-то пусто, на странице
# политики висит плашка «Черновик».
PRIVACY_ADDRESS = {
    "ru": env("PRIVACY_ADDRESS_RU", default=""),
    "es": env("PRIVACY_ADDRESS_ES", default=""),
}
PRIVACY_SERVER = {
    "ru": env("PRIVACY_SERVER_RU", default=""),
    "es": env("PRIVACY_SERVER_ES", default=""),
}

# Куда контейнер backup складывает зашифрованные копии. Пусто — бэкапов на этой
# машине нет (разработка), и отправлять нечего.
BACKUP_DIR = env("BACKUP_DIR", default="")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Логи. Всё пишем в stdout контейнера — их и показывает docker compose logs.
#
# Без этого блока при DEBUG=False трейсбеки пятисоток не видно нигде: свой
# консольный обработчик Django включает фильтром require_debug_true, а
# django.request отдаёт ошибку только в mail_admins — почтой мы не пользуемся
# и ADMINS не заполняли. Ошибка на сайте оставалась бы одной строкой access-лога
# gunicorn со статусом 500, без единой подсказки, где она случилась.
LOG_LEVEL = env("LOG_LEVEL", default="INFO")

# Писать ли репетитору в Telegram об ошибках (core/alerts.py). В разработке
# ошибки и так перед глазами.
ERROR_ALERTS = not DEBUG

LOGGING = {
    "version": 1,
    # Настройки Django применяются первыми, наши поверх. Гасить чужие логгеры
    # нельзя: без них пропадут сообщения самого Django.
    "disable_existing_loggers": False,
    "formatters": {
        "console": {
            "format": "{asctime} {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "console"},
        "tutor": {"class": "core.alerts.TutorAlertHandler", "level": "ERROR"},
    },
    # Корень ловит всё, что не перехватили именные логгеры: и наши core.* и
    # bot.*, и библиотеки.
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # Тот самый логгер, которым Django пишет трейсбеки необработанных
        # исключений. propagate False — чтобы запись не ушла в корень второй раз.
        "django.request": {
            "handlers": ["console", "tutor"],
            "level": "ERROR",
            "propagate": False,
        },
        # Только наш код, а не корень: библиотеки пишут ERROR на каждый обрыв
        # сети и на каждого робота, который стучится по чужому имени.
        "core": {"handlers": ["tutor"]},
        "bot": {"handlers": ["tutor"]},
    },
}
