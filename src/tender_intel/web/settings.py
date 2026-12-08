"""Django settings for the customer app. Database, secrets and debug all come from the
same Settings object the workers use, so there is one source of configuration."""

from __future__ import annotations

from pathlib import Path

from tender_intel.config import get_settings

_settings = get_settings()

SECRET_KEY = _settings.web_secret_key
DEBUG = _settings.web_debug
ALLOWED_HOSTS = _settings.web_allowed_hosts

# One URL for every process; django-environ style parsing is avoided because the
# SQLAlchemy URL already carries driver, credentials and port.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _settings.database_url.split("/")[-1].split("?")[0],
    }
}

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "tender_intel.web.apps.WebConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "tender_intel.web.urls"
WSGI_APPLICATION = "tender_intel.web.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [Path(__file__).parent / "templates"],
        "APP_DIRS": False,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Media is kept in the storage backend, not on the web host's disk.
MEDIA_ROOT = Path(_settings.web_media_root)
