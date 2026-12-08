from __future__ import annotations

from celery import Celery

from tender_intel.config import get_settings

settings = get_settings()
app = Celery("tender_intel", broker=settings.redis_url, backend=settings.redis_url)
app.conf.task_default_queue = "extract"
app.conf.task_routes = {
    "tender_intel.worker.crawl_gem": {"queue": "crawl"},
    "tender_intel.worker.parse_documents": {"queue": "parse"},
    "tender_intel.worker.extract_tender": {"queue": "extract"},
    "tender_intel.worker.send_digests": {"queue": "digest"},
    "tender_intel.worker.recompute_matches": {"queue": "match"},
    "tender_intel.worker.index_tender": {"queue": "search"},
}
app.conf.task_acks_late = True
app.conf.worker_prefetch_multiplier = 1

# Everything runs on a schedule; nothing enqueues work without it.
app.conf.beat_schedule = {
    "crawl-gem": {
        "task": "tender_intel.worker.crawl_gem",
        "schedule": 3600.0,
    },
    "send-digests": {
        "task": "tender_intel.worker.send_digests",
        "schedule": 86400.0,
    },
    "recompute-matches": {
        "task": "tender_intel.worker.recompute_matches",
        "schedule": 3600.0,
    },
}


@app.task(bind=True, max_retries=5, acks_late=True)
def crawl_gem(self) -> dict:
    """Crawl GeM, dedup, enqueue changed tenders for parsing."""
    import anyio

    from tender_intel.db import SessionLocal
    from tender_intel.ingestion.gem import PageCursorStore, default_adapter
    from tender_intel.ingestion.runner import IngestionRunner
    from tender_intel.models import AdapterState

    adapter = default_adapter(settings.crawler_requests_per_minute)

    async def collect() -> list:
        session = SessionLocal()
        store = PageCursorStore(session, AdapterState)
        adapter._state = store  # noqa: SLF001 - adapter state is injected per run
        runner = IngestionRunner(session)
        stop = runner.known_source_ids("gem")
        stubs = []
        try:
            async with adapter._client:  # noqa: SLF001 - client lifetime owned by the task
                async for stub in adapter.list_tenders(
                    since=runner.today(), cursor=None, stop_at_source_ids=stop
                ):
                    stubs.append(stub)
        except Exception as exc:
            store.record_error("gem", str(exc))
            raise
        return runner.upsert(stubs)

    changed = anyio.run(collect)
    for tender in changed:
        parse_documents.delay(tender.id)
    return {"changed": len(changed)}


@app.task(bind=True, max_retries=5, acks_late=True)
def parse_documents(self, tender_id: int) -> dict:
    """Download this tender's documents, store them, and hand the tender to extraction."""
    from tender_intel.db import SessionLocal
    from tender_intel.extraction.run import download_documents
    from tender_intel.models import Tender
    from tender_intel.storage import default_storage, document_key

    session = SessionLocal()
    try:
        tender = session.get(Tender, tender_id)
        if tender is None:
            return {"tender_id": tender_id, "status": "missing"}
        docs = download_documents(tender, [tender.raw_url], fetch=_fetch)
        # Persist before extraction: the extraction task then reads the stored copy, so
        # a portal that deletes the document mid-pipeline cannot change what was cited.
        store = default_storage()
        keys = [store.put(document_key(tender_id, d.data), d.data) for d in docs]
        extract_tender.delay(tender_id, keys)
        return {"tender_id": tender_id, "documents": len(docs)}
    finally:
        session.close()


@app.task(bind=True, max_retries=5, acks_late=True)
def extract_tender(self, tender_id: int, anchors: list[str] | None = None) -> dict:
    """Extract once, persist for every customer. Retries only on transport errors;
    a schema or validation failure lands in the review queue and is not retried.
    Anchors are storage keys from parse_documents; a bare URL still works."""
    from tender_intel.db import SessionLocal
    from tender_intel.extraction.llm import OpenAiClient
    from tender_intel.extraction.ocr import default_ocr
    from tender_intel.extraction.run import DocumentPayload, download_documents, run_extraction
    from tender_intel.models import Tender
    from tender_intel.storage import default_storage

    session = SessionLocal()
    try:
        tender = session.get(Tender, tender_id)
        if tender is None:
            return {"tender_id": tender_id, "status": "missing"}
        try:
            annotations = anchors or [tender.raw_url]
            if annotations and not annotations[0].startswith(("http://", "https://")):
                store = default_storage()
                docs = [
                    DocumentPayload(data=store.get(key), url=key) for key in annotations
                ]
            else:
                docs = download_documents(tender, annotations, fetch=_fetch)
            result = run_extraction(session, tender, docs, OpenAiClient(), default_ocr())
        except Exception as exc:  # noqa: BLE001 - classified below
            if _is_transient(exc) and self.request.retries < self.max_retries:
                raise self.retry(exc=exc, countdown=30 * (self.request.retries + 1))
            raise
        index_tender.delay(tender_id)
        return {
            "tender_id": tender_id,
            "status": result.status,
            "problems": result.problems,
        }
    finally:
        session.close()


def _fetch(url: str) -> bytes:
    import httpx

    from tender_intel.config import get_settings

    response = httpx.get(url, timeout=60.0, headers={"User-Agent": get_settings().crawler_user_agent})
    response.raise_for_status()
    return response.content


def _is_transient(exc: BaseException) -> bool:
    try:
        import httpx
    except ImportError:
        return False
    return isinstance(exc, (httpx.HTTPError, TimeoutError, ConnectionError))


@app.task
def send_digests(company_id: int | None = None) -> dict:
    """Daily digest. SMTP when configured, otherwise an outbox directory."""
    from tender_intel import digest
    from tender_intel.db import SessionLocal

    if settings.digest_outbox_dir:
        send = digest.OutboxSender(settings.digest_outbox_dir).send
    elif settings.smtp_host:
        send = digest.SmtpSender(
            settings.smtp_host, settings.smtp_port, settings.smtp_user, settings.smtp_password
        ).send
    else:
        return {"status": "not_configured", "hint": "set TI_SMTP_HOST or TI_DIGEST_OUTBOX_DIR"}

    session = SessionLocal()
    try:
        return digest.send_company_digests(session, send, company_id=company_id)
    finally:
        session.close()


@app.task(bind=True, max_retries=5, acks_late=True)
def recompute_matches(self, company_id: int | None = None) -> dict:
    """Nightly safety sweep, or one company on a profile/document change."""
    from tender_intel.db import SessionLocal
    from tender_intel.matching.compute import recompute

    session = SessionLocal()
    try:
        count = recompute(session, company_id=company_id)
        return {"companies": count}
    finally:
        session.close()


@app.task(bind=True, max_retries=3, acks_late=True)
def index_tender(self, tender_id: int) -> dict:
    """Best-effort semantic index of one extracted tender. No-op without TI_QDRANT_URL."""
    from tender_intel.db import SessionLocal
    from tender_intel.models import Tender
    from tender_intel.search import after_extraction

    session = SessionLocal()
    try:
        tender = session.get(Tender, tender_id)
        if tender is None:
            return {"tender_id": tender_id, "status": "missing"}
        return {"tender_id": tender_id, "indexed": after_extraction(session, tender)}
    finally:
        session.close()
