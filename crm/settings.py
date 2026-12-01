import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key
from django.core.exceptions import ImproperlyConfigured


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CRM_DATA_DIR", BASE_DIR / ".local")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

SECRET_KEY = os.environ.get("CRM_SECRET_KEY") or get_random_secret_key()
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
ROOT_URLCONF = "crm.urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "crm",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "crm.sqlite3",
        "OPTIONS": {"transaction_mode": "IMMEDIATE"},
    },
}
AUTH_USER_MODEL = "crm.Account"
AUTHENTICATION_BACKENDS = ["crm.auth.PhoneBackend"]
LOGIN_URL = "login"

LANGUAGE_CODE = "ru"
TIME_ZONE = "Europe/Moscow"
USE_TZ = True
try:
    CRM_BREAK_MINUTES = int(os.environ.get("CRM_BREAK_MINUTES", "30"))
except ValueError as error:
    raise ImproperlyConfigured("CRM_BREAK_MINUTES должен быть целым числом.") from error
if CRM_BREAK_MINUTES < 30:
    raise ImproperlyConfigured("CRM_BREAK_MINUTES должен быть не меньше 30.")
try:
    CRM_HOLD_MINUTES = int(os.environ.get("CRM_HOLD_MINUTES", "10"))
    CRM_CANCEL_NOTICE_MINUTES = int(os.environ.get("CRM_CANCEL_NOTICE_MINUTES", "0"))
except ValueError as error:
    raise ImproperlyConfigured("Интервалы резервирования и отмены должны быть целыми числами.") from error
if CRM_HOLD_MINUTES < 1 or CRM_CANCEL_NOTICE_MINUTES < 0:
    raise ImproperlyConfigured("Резерв должен быть положительным, срок предупреждения — неотрицательным.")
STATIC_URL = "/static/"
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"dated": {"format": "{asctime} {levelname} {message}", "style": "{"}},
    "handlers": {
        "local_file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": DATA_DIR / "errors.log",
            "encoding": "utf-8",
            "maxBytes": 1_000_000,
            "backupCount": 2,
            "formatter": "dated",
            "delay": True,
        },
    },
    "loggers": {"django.request": {"handlers": ["local_file"], "level": "ERROR"}},
}
