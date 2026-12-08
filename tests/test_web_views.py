"""Drives the Django views with real HTTP requests.

Django's own tables (auth, sessions) live in SQLite; the application models go
through SQLAlchemy, which is pointed at an in-memory SQLite database here. RLS is
PostgreSQL-only, so set_tenant is a no-op for this test; the tenancy logic itself
is covered in test_storage_tenancy.py.
"""

from __future__ import annotations

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "django_test_settings")

import django  # noqa: E402

django.setup()

import pytest  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test import Client  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from tender_intel import models  # noqa: E402
from tender_intel.web import views  # noqa: E402


@compiles(postgresql.ARRAY, "sqlite")
def _array_as_json(element, compiler, **kw):
    # The models use PostgreSQL ARRAY; SQLite stores it as JSON for this test only.
    return "JSON"


@compiles(postgresql.JSONB, "sqlite")
def _jsonb_as_json(element, compiler, **kw):
    return "JSON"


def _install_sqlite_array_binders():
    """SQLite has no list parameter type, so bind lists as JSON for this test only."""
    import json

    array_class = postgresql.ARRAY

    original_adapt = array_class.bind_processor

    def bind_processor(self, dialect):
        if dialect.name != "sqlite":
            return original_adapt(self, dialect)

        def process(value):
            return None if value is None else json.dumps(value)

        return process

    array_class.bind_processor = bind_processor

    original_result = array_class.result_processor

    def result_processor(self, dialect, coltype):
        if dialect.name != "sqlite":
            return original_result(self, dialect, coltype)

        def process(value):
            return None if value is None else json.loads(value)

        return process

    array_class.result_processor = result_processor


_install_sqlite_array_binders()


def _primary_key_integer_hook():
    """PostgreSQL BIGSERIAL autoincrements; SQLite only does for INTEGER primary keys.
    Rewrite the emitted column type for this test only."""
    from sqlalchemy import BigInteger
    from sqlalchemy.schema import CreateTable

    @compiles(CreateTable, "sqlite")
    def _create_table(element, compiler, **kw):
        text = compiler.visit_create_table(element, **kw)
        for column in element.element.columns:
            if isinstance(column.type, BigInteger) and column.autoincrement in (True, "auto"):
                text = text.replace(
                    f"\n\t{column.name} BIGINT NOT NULL",
                    f"\n\t{column.name} INTEGER NOT NULL",
                )
        return text


_primary_key_integer_hook()

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
Session = sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def _schema(monkeypatch):
    models.Base.metadata.create_all(engine)
    monkeypatch.setattr(views, "SessionLocal", Session)
    monkeypatch.setattr(views, "set_tenant", lambda session, tenant_id: None)
    call_command("migrate", verbosity=0, run_syncdb=True)
    yield
    call_command("flush", verbosity=0, interactive=False)
    models.Base.metadata.drop_all(engine)


@pytest.fixture
def client():
    return Client()


def _signup(client, username="buyer1", password="Str0ng-Pass-123"):
    user = get_user_model().objects.create_user(username=username, password=password)
    client.force_login(user)
    with Session() as s:
        s.add(models.Company(tenant_id=1, owner_username=username, name="", categories=[]))
        s.commit()
    return user


def test_signup_page_renders(client):
    r = client.get("/signup/")
    assert r.status_code == 200
    assert b"<form" in r.content.lower()


def test_dashboard_redirects_to_profile_without_a_company(client):
    user = get_user_model().objects.create_user(username="nocompany", password="Str0ng-Pass-123")
    client.force_login(user)
    r = client.get("/")
    assert r.status_code == 302
    assert "/profile/" in r["Location"]


def test_profile_saves_and_dashboard_reads_back(client):
    _signup(client)
    r = client.post(
        "/profile/",
        {
            "name": "Acme Traders",
            "udyam_no": "UDYAM-XX-00-0000001",
            "annual_turnover_inr": "12500000",
            "years_in_business": "6",
            "categories": "it, furniture",
            "service_states": "maharashtra",
        },
    )
    assert r.status_code == 302
    assert "/" == r["Location"] or r["Location"].endswith("/")

    with Session() as s:
        company = s.query(models.Company).one()
        assert company.name == "Acme Traders"
        assert company.categories == ["it", "furniture"]
        assert int(company.annual_turnover_inr) == 12500000

    page = client.get("/")
    assert page.status_code == 200
    assert b"Acme Traders" in page.content


def test_profile_rejects_empty_company_name(client):
    _signup(client)
    assert client.post("/profile/", {"name": "   "}).status_code == 400


def test_dashboard_renders_a_match(client):
    _signup(client)
    with Session() as s:
        company = s.query(models.Company).one()
        tender = models.Tender(
            source="gem", source_id="GEM-1", title="Supply of office chairs",
            raw_url="https://example.invalid/GEM-1", content_hash="0" * 64,
            status="open",
        )
        s.add(tender)
        s.flush()
        s.add(
            models.Match(
                company_id=company.id, tender_id=tender.id,
                match_score=0.87, verdict="fit", gaps=[],
            )
        )
        s.commit()
    r = client.get("/")
    assert r.status_code == 200
    assert b"office chairs" in r.content
    assert b"87%" in r.content


def test_checkout_without_provider_refuses_rather_than_faking(client):
    _signup(client)
    r = client.post("/billing/checkout/", follow=True)
    assert r.status_code == 200
    assert "/billing/" in r.redirect_chain[-1][0]
