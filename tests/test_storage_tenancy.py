import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tender_intel.storage import LocalStorage, document_key  # noqa: E402
from tender_intel.tenancy import (  # noqa: E402
    TENANT_TABLES,
    TENANT_VIA_COMPANY,
    enable_rls_sql,
    set_tenant,
)


def test_storage_round_trip(tmp_path):
    store = LocalStorage(tmp_path)
    key = document_key(7, b"%PDF-1.4 hello")
    assert store.put(key, b"%PDF-1.4 hello") == key
    assert store.get(key) == b"%PDF-1.4 hello"
    assert store.exists(key)


def test_storage_key_is_content_addressed():
    assert document_key(7, b"a") == document_key(7, b"a")
    assert document_key(7, b"a") != document_key(7, b"b")


def test_storage_rejects_escaping_key(tmp_path):
    import pytest

    with pytest.raises(ValueError):
        LocalStorage(tmp_path).put("../outside.pdf", b"x")


def test_rls_covers_every_tenant_table():
    statements = enable_rls_sql()
    for table in TENANT_TABLES + TENANT_VIA_COMPANY:
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in statements
    for table in ("tenders", "tender_extractions", "adapter_state"):
        assert not any(table in s for s in statements), f"{table} is not tenant-scoped"


def test_matches_is_scoped_through_its_company():
    # Match has no tenant_id column; a policy naming one would fail to create.
    policy = next(
        s for s in enable_rls_sql() if s.startswith("CREATE POLICY") and " ON matches " in s
    )
    assert "company_id IN (SELECT id FROM companies" in policy
    assert "matches.tenant_id" not in policy


def test_rls_policy_compares_to_session_setting():
    assert any("current_setting('app.tenant_id', true)::bigint" in s for s in enable_rls_sql())


def test_set_tenant_uses_set_local(monkeypatch):
    calls = []

    class FakeSession:
        def execute(self, clause, params):
            calls.append((str(clause), params))

    set_tenant(FakeSession(), 42)
    assert calls and calls[0][1] == {"tid": "42"}
