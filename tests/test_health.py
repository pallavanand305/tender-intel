from __future__ import annotations

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "django_test_settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402


def test_healthz_is_liveness_only(client=None):
    r = Client().get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
