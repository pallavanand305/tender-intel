"""Customer web app: sign-up, company profile, document upload, match list, billing.

Runs against the same PostgreSQL tables as the API and workers; it does not own a
second schema. Tenant scoping goes through tenancy.set_tenant on each request, so a
logged-in user can only ever read their own tenant's rows."""

from __future__ import annotations

from tender_intel.web.settings import *  # noqa: F401,F403
