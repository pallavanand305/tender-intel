"""Row-Level Security for tenant isolation.

Every tenant-scoped table gets a policy comparing row.tenant_id to the session
variable app.tenant_id. Without a value set the comparison is NULL, which fails
closed: an unscoped session reads nothing tenant-scoped.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

TENANT_TABLES = ("companies", "company_documents", "alert_deliveries")

# Keyed by (company_id, tender_id) with no tenant_id of its own, so its policy scopes
# through the owning company rather than a column it does not have.
TENANT_VIA_COMPANY = ("matches",)

TENANT_VAR = "app.tenant_id"

SCOPE_DIRECT = f"tenant_id = current_setting('{TENANT_VAR}', true)::bigint"
SCOPE_VIA_COMPANY = (
    "company_id IN (SELECT id FROM companies WHERE "
    f"tenant_id = current_setting('{TENANT_VAR}', true)::bigint)"
)


def enable_rls_sql(
    tables: tuple[str, ...] = TENANT_TABLES, via_company: tuple[str, ...] = TENANT_VIA_COMPANY
) -> list[str]:
    """No FORCE: the table owner (migrations, worker) bypasses; the API role does not."""
    statements: list[str] = []
    for table in tables:
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        statements.append(f"CREATE POLICY tenant_isolation ON {table} USING ({SCOPE_DIRECT})")
    for table in via_company:
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        statements.append(f"CREATE POLICY tenant_isolation ON {table} USING ({SCOPE_VIA_COMPANY})")
    return statements


def set_tenant(session: Session, tenant_id: int) -> None:
    """Scope the current transaction. SET LOCAL dies with the transaction, so a
    pooled connection cannot leak one tenant's scope into the next request."""
    session.execute(text(f"SELECT set_config('{TENANT_VAR}', :tid, true)"), {"tid": str(tenant_id)})
