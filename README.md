# Tender Intel

AI tender intelligence for Indian suppliers: crawl GeM, extract eligibility/EMD/deadline
facts with page citations, check them against a company profile, alert daily.

## Repository layout (A to Z)

```
docs/                  architecture, MVP spec, extraction schema, interview script
infra/                 Terraform: VPC, RDS, S3, SQS, ECR, Fargate, alarms
src/
  tender_intel/
    config.py          env-driven settings (one object, validated at startup)
    db.py              SQLAlchemy engine/session
    models.py          all tables from ARCHITECTURE.md section 3
    ingestion/
      base.py          PortalAdapter protocol + shared rate limiter
      gem.py           GeM adapter (incremental, cursor-based)
      runner.py        crawl -> dedup -> enqueue pipeline
    extraction/
      parse.py         PDF -> text -> OCR fallback
      schema.py        Pydantic extraction models
      validators.py    deterministic post-LLM checks  (done)
      pipeline.py      extract -> validate -> persist -> review queue
      ocr.py           OCR fallback for scanned PDFs (Tesseract or none)
    matching/
      rules.py         hard eligibility rules (pure, unit-tested)
      engine.py        compose verdict + citations from extraction
      scoring.py       verdict -> 0-1 match score, alert threshold
      compute.py       extraction -> verdict -> score -> matches row
    api/
      main.py          FastAPI: /health, /tenders/{id}, /companies/{id}/matches
    web/               Django customer app: signup, profile, docs, matches, billing
    storage.py         content-addressed document storage (local dir or S3)
    tenancy.py         RLS policy + per-request app.tenant_id
    digest.py          daily per-company digest, alert_deliveries ledger
    search.py          Qdrant index/search over tender text
    billing.py         subscription + calendar-month invoice
    worker.py          Celery app + tasks (crawl, parse, extract, match, digest, index)
  tests/
migrations/            Alembic revision 0002 (no alembic.ini or env.py yet)
```

## Run locally

```bash
python -m venv .venv && .venv/Scripts/activate     # Windows
python -m pytest -q                               # 102 tests, no services needed
```

Tests run against SQLite. `pip install -e ".[dev]"` installs the declared dependencies
(plus `.[ocr]` for Tesseract OCR). No Docker is assumed: start Postgres and Redis
before running the API or a worker, and point `TI_DATABASE_URL` / `TI_REDIS_URL`
at them. Migrations: `alembic upgrade head` (PostgreSQL only; the
environment refuses any other URL).

Optional integrations are off by default and no-op or refuse when unset:

| Setting | Without it |
|---|---|
| `TI_S3_LOCAL_ROOT` or S3 credentials | documents go to the S3 bucket in `TI_S3_BUCKET` |
| `TI_OCR_PROVIDER=tesseract` | scanned PDFs are skipped, not guessed at |
| `TI_DIGEST_OUTBOX_DIR` or `TI_SMTP_HOST` | `send_digests` returns `not_configured` |
| `TI_QDRANT_URL` | indexing is skipped; matching still works on rules |
| `TI_RAZORPAY_*` | checkout reports an error instead of taking a payment |

## Status

This is a working codebase, not a deployed system.

| Piece | State |
|---|---|
| Extraction validators, rules engine, matching score | tests pass |
| Crawler, extraction pipeline, digest, storage, billing, search | unit-tested against SQLite and fakes |
| Django customer app | `manage.py check` passes; no view test, no request has been served |
| FastAPI service, Celery worker | import clean; never run against Postgres or Redis |
| Row-Level Security (`tenancy.py`) | policies generated; `matches` scopes through its company (it has no `tenant_id`); never applied to a database |
| Migrations 0001 + 0002 | full chain generates valid PostgreSQL DDL (`alembic upgrade head --sql`, asserted in `tests/test_migrations.py`); never applied to a live database |
| Terraform (`infra/main.tf`) | never validated |

Nothing has run end to end against a real portal, database, mail server or storage
bucket. The tests prove the logic; they do not prove the wiring.

## Safety notes baked into the code

- `RateLimiter` caps requests per domain across all workers; `robots.txt` is checked
  before the first fetch and every 24h. With `TI_CRAWLER_ROBOTS_ALLOW=false` a
  portal that forbids crawling is refused rather than ignored.
- Every extracted field keeps `{value, span, page, confidence}`; `validators.py`
  rejects any span that is not a literal substring of the page text.
- Eligibility never returns `eligible` without citations; ambiguous clauses return
  `unknown` rather than a guess.
