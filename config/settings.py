import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

# Значения из файла .env не заменяют переменные окружения, заданные снаружи (например, в docker-compose):
# иначе смонтированный в контейнер файл .env отменял бы настройки, которые compose задает контейнеру принудительно
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str | int = "") -> str:
    """Возвращает значение переменной окружения. Пустое значение (например, строка NAME= в файле .env,
    скопированном из шаблона) приравнивается к незаданному, и возвращается значение по умолчанию."""

    value = os.getenv(name, "").strip()
    return value if value else str(default)


def env_list(name: str, default: str = "") -> list[str]:
    """Возвращает список значений переменной окружения, перечисленных через запятую.
    Пробелы вокруг значений и пустые элементы отбрасываются: незаданная переменная дает пустой список,
    а не список из одной пустой строки, который Django и django-cors-headers считают ошибкой."""

    return [item.strip() for item in env(name, default).split(",") if item.strip()]


TEST_MODE = env("TEST_MODE", "False").lower() == "true"

SECRET_KEY = os.getenv("SECRET_KEY")

DEBUG = env("DEBUG", "").lower() == "true"

USE_TELEGRAM_INTEGRATION = env("USE_TELEGRAM_INTEGRATION", "True").lower() == "true"

USE_TEST_WEBHOOK = env("USE_TEST_WEBHOOK", "False").lower() == "true"

CURRENT_SITE = env("CURRENT_SITE", "http://localhost:8000")

# По умолчанию допускаются любые адреса. Для продакшена рекомендуется перечислить допустимые адреса через запятую
ALLOWED_HOSTS: list = env_list("ALLOWED_HOSTS", "*")

WEBHOOK_PATH = CURRENT_SITE + "/users/webhook/"

if DEBUG and USE_TELEGRAM_INTEGRATION and USE_TEST_WEBHOOK:
    WEBHOOK_PATH = env("TEST_WEBHOOK_PATH", "http://localhost:8000")
    WEBHOOK_PATH += "/users/webhook/"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "django_filters",
    "django_celery_beat",
    "corsheaders",
    "drf_spectacular",
    "habits",
    "users",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DB_NAME"),
        "USER": os.getenv("DB_USER"),
        "PASSWORD": os.getenv("DB_PASSWORD"),
        "HOST": env("DB_HOST", "db"),
        "PORT": "5432",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

AUTH_USER_MODEL = "users.CustomUser"

TIME_ZONE = env("LOCAL_TIME_ZONE", "UTC")

USE_I18N = True

USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Тестовые данные, общие для всех приложений
FIXTURE_DIRS = [BASE_DIR / "fixtures"]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "config.exceptions.custom_exception_handler",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=int(env("ACCESS_TOKEN_LIFETIME", 5))),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=int(env("REFRESH_TOKEN_LIFETIME", 1))),
}

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = env("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(env("EMAIL_PORT", 587))
EMAIL_USE_TLS = env("EMAIL_USE_TLS", "True").lower() == "true"
EMAIL_USE_SSL = env("EMAIL_USE_SSL", "False").lower() == "true"
# Без ограничения запрос регистрации при недоступном SMTP-сервере ждал бы ответа до системного таймаута сети
EMAIL_TIMEOUT = int(env("EMAIL_TIMEOUT", 10))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD")

TG_BOT_LINK_HEAD = env("TG_BOT_LINK", "")
TG_BOT_ACCESS = env("TG_BOT_ACCESS", "")
TG_WEBHOOK_SECRET = env("TG_WEBHOOK_SECRET", "")

if TEST_MODE:
    REDIS_HOST = "localhost"
else:
    REDIS_HOST = env("REDIS_HOST", "redis")
REDIS_URL = "redis://" + REDIS_HOST + ":" + env("REDIS_PORT", "6379") + "/"

CACHE_DB = env("CACHE_DB", "1")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": f"{REDIS_URL}{CACHE_DB}"}}

CELERY_BROKER_DB = env("CELERY_BROKER_DB", "2")
CELERY_BROKER_URL = f"{REDIS_URL}{CELERY_BROKER_DB}"
CELERY_RESULT_DB = env("CELERY_RESULT_DB", "3")
CELERY_RESULT_BACKEND = f"{REDIS_URL}{CELERY_RESULT_DB}"
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = env("CELERY_TASK_TRACK_STARTED", "true").lower() == "true"
CELERY_TASK_TIME_LIMIT = int(env("CELERY_TASK_TIME_LIMIT", 63))

CELERY_BEAT_SCHEDULE = {
    "scheduled_prepare_events": {
        "task": "habits.tasks.scheduled_prepare_events",
        "schedule": timedelta(minutes=1),
    },
    "execute_tg_messages_sending": {
        "task": "habits.tasks.execute_tg_messages_sending",
        "schedule": timedelta(seconds=1),
    },
}

if DEBUG:
    CORS_ALLOW_ALL_ORIGINS = True
else:
    CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS")
    CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

SPECTACULAR_SETTINGS = {
    "TITLE": "Favorite Habits API",
    "DESCRIPTION": "Favorite Habits description",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

if TEST_MODE:
    # Известный ключ используется, только если настоящий не задан. Режим отладки в тестовом режиме не включается
    SECRET_KEY = SECRET_KEY or "django-secret_test_key_used_only_in_test_mode"
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "test_db",
            "USER": "test_user",
            "PASSWORD": "test_password",
            "HOST": "localhost",
            "PORT": "5432",
        }
    }
    CSRF_TRUSTED_ORIGINS = ["redis://localhost"]
    CORS_ALLOWED_ORIGINS = ["redis://localhost"]
