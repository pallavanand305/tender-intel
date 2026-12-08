"""The migration chain must produce runnable PostgreSQL DDL. Offline mode needs no
database, so this runs anywhere and catches exactly the bug it was written for: a
column whose type is a ForeignKey compiles to NullType and fails at CREATE TABLE."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402


@pytest.fixture(scope="module")
def ddl(tmp_path_factory):
    out = tmp_path_factory.mktemp("ddl") / "upgrade.sql"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option(
        "sqlalchemy.url", "postgresql+psycopg://u:p@localhost:5432/x"
    )
    cfg.attributes["url_override"] = "postgresql+psycopg://u:p@localhost:5432/x"
    with out.open("w") as handle:
        cfg.output_buffer = handle  # consumed by run_migrations_offline
        command.upgrade(cfg, "head", sql=True)
    return out.read_text()


def test_every_model_table_is_created(ddl):
    from tender_intel.db import Base
    import tender_intel.models  # noqa: F401 - registers the tables

    for table in Base.metadata.tables:
        assert f"CREATE TABLE {table} (" in ddl, f"{table} is never created"


def test_rls_policies_are_applied_from_revision_0002(ddl):
    assert ddl.count("CREATE POLICY tenant_isolation") == 4
    assert "ON matches USING (company_id IN" in ddl


def test_chain_order_is_base_then_tenancy(ddl):
    assert ddl.index("CREATE TABLE companies (") < ddl.index("ADD COLUMN IF NOT EXISTS owner_username")
