"""Tenancy and billing columns: owner_username on companies, RLS on every
 tenant-scoped table. Postgres-only; SQLite has no ROW LEVEL SECURITY.

 Revision ID: 0002_tenancy_billing
 Revises: 0001_base_schema (the tables are created there)
"""

from __future__ import annotations

from alembic import op

from tender_intel.tenancy import enable_rls_sql

revision = "0002_tenancy_billing"
down_revision = "0001_base_schema"


def upgrade() -> None:
    op.execute("ALTER TABLE companies ADD COLUMN IF NOT EXISTS owner_username VARCHAR(150)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_company_owner ON companies (owner_username)"
    )
    op.execute(
        "ALTER TABLE company_documents ADD COLUMN IF NOT EXISTS tenant_id BIGINT"
    )
    op.execute(
        "UPDATE company_documents AS d SET tenant_id = c.tenant_id "
        "FROM companies AS c WHERE d.company_id = c.id AND d.tenant_id IS NULL"
    )
    op.execute("ALTER TABLE company_documents ALTER COLUMN tenant_id SET NOT NULL")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_company_documents_tenant_id ON company_documents (tenant_id)"
    )
    for statement in enable_rls_sql():
        op.execute(statement)


def downgrade() -> None:
    from tender_intel.tenancy import TENANT_TABLES, TENANT_VIA_COMPANY

    for table in TENANT_TABLES + TENANT_VIA_COMPANY:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP INDEX IF EXISTS ix_company_documents_tenant_id")
    op.execute("ALTER TABLE company_documents DROP COLUMN IF EXISTS tenant_id")
    op.execute("DROP INDEX IF EXISTS uq_company_owner")
    op.execute("ALTER TABLE companies DROP COLUMN IF EXISTS owner_username")
