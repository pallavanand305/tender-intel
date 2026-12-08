"""A Django settings module that mirrors the real one but points Django's own
tables (auth, sessions) at a local SQLite file, so the views can be driven with real
requests on a machine without PostgreSQL. The real settings stay untouched."""

from tender_intel.web.settings import *  # noqa: F401,F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": "test-web-views.sqlite3",
        "TEST": {"NAME": "test-web-views.sqlite3"},
    }
}
