from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

import structlog

from tender_intel.ingestion.base import PoliteClient, RateLimiter, TenderStub

log = structlog.get_logger(__name__)

BASE = "https://bidplus.gem.gov.in"
SEARCH = f"{BASE}/all-bids-data"
MAX_ATTEMPTS = 5


class PageSource(Protocol):
    """Where the adapter remembers its last completed page between runs."""

    def load_cursor(self, source: str) -> str | None: ...

    def save_cursor(self, source: str, cursor: str) -> None: ...


@dataclass
class StateEntry:
    cursor: str
    last_listing: dict[str, Any] = field(default_factory=dict)


class InMemoryCursorStore:
    """Test and single-process stand-in for the `adapter_state` table."""

    def __init__(self) -> None:
        self._rows: dict[str, StateEntry] = {}

    def load_cursor(self, source: str) -> str | None:
        entry = self._rows.get(source)
        return entry.cursor if entry else None

    def save_cursor(self, source: str, cursor: str) -> None:
        existing = self._rows.get(source, StateEntry(cursor))
        self._rows[source] = StateEntry(cursor=cursor, last_listing=existing.last_listing)


class PageCursorStore:
    """`adapter_state` backed by a session: the page listing does not change order, so
    the last fully-walked page plus a hash of each bid on it is enough to resume.
    Bids deleted by the portal shift pages back; without the listing snapshot a resume
    would silently skip every bid that moved."""

    def __init__(self, session: Any, model: Any) -> None:
        self._session = session
        self._model = model

    def load_entry(self, source: str) -> StateEntry | None:
        row = self._session.get(self._model, source)
        if row is None or not row.cursor:
            return None
        raw = row.last_listing or "{}"
        return StateEntry(cursor=row.cursor, last_listing=json.loads(raw) if isinstance(raw, str) else raw)

    def load_cursor(self, source: str) -> str | None:
        entry = self.load_entry(source)
        return entry.cursor if entry else None

    def save_cursor(self, source: str, cursor: str) -> None:
        self.save_page(source, cursor, None)

    def save_page(self, source: str, cursor: str, listing: dict[str, Any] | None) -> None:
        row = self._session.get(self._model, source)
        if row is None:
            row = self._model(source=source)
            self._session.add(row)
        row.cursor = cursor
        row.last_success_at = _utcnow()
        if listing is not None:
            row.last_listing = json.dumps(listing, sort_keys=True)
        self._session.commit()

    def record_error(self, source: str, error: str) -> None:
        row = self._session.get(self._model, source)
        if row is None:
            row = self._model(source=source)
            self._session.add(row)
        row.last_error = error[:2000]
        self._session.commit()


def _utcnow():
    from datetime import UTC, datetime

    return datetime.now(UTC)


class GemAdapter:
    """GeM bid listing via the public bid list endpoint.

    The endpoint is a documented *page number* API, not a cursor API, so `cursor`
    here is the last page we successfully completed. New bids are appended to
    page 1; we walk forward until we hit a source_id we have already stored.

    NOTE: endpoint shape verified against bidplus.gem.gov.in only for the page-1
    listing. Confirm the `search` payload and the per-bid document links before
    relying on this in production (see MVP_SPEC week 1 canary test).
    """

    source = "gem"

    def __init__(
        self, client: PoliteClient, page_size: int = 10, state: PageSource | None = None
    ) -> None:
        self._client = client
        self._page_size = page_size
        self._state = state if state is not None else InMemoryCursorStore()

    async def _fetch_page(self, page: int) -> list[dict]:
        payload = {"searchBid": "", "page": page, "param": {"searchBid": ""}}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                resp = await self._client.get(f"{SEARCH}?payload={_q(payload)}")
                resp.raise_for_status()
                return _parse_bids(resp.json())
            except Exception as exc:  # noqa: BLE001 - retried below
                if attempt == MAX_ATTEMPTS:
                    log.error("gem_page_failed", page=page, attempts=attempt, error=str(exc))
                    raise
                backoff = min(60, 2**attempt) + (attempt * 0.37)
                await asyncio.sleep(backoff)
        return []

    async def list_tenders(
        self, since: date, cursor: str | None, stop_at_source_ids: set[tuple[str, str]] | None = None
    ) -> AsyncIterator[TenderStub]:
        start = int(cursor or self._state.load_cursor(self.source) or 1)
        # New bids land on page 1, and page N is only reachable by walking N-1 first,
        # so a run always starts at page 1 and stops at the first stored id. The saved
        # cursor is a watermark for observation only, never a start page.
        page = 1
        newest = start
        while True:
            bids = await self._fetch_page(page)
            if not bids:
                return
            listing = {str(b.get("bid_id") or b.get("doc_id")): _bid_hash(b) for b in bids}
            for bid in bids:
                stub = _to_stub(bid)
                # Only this portal's own ids mean "already stored"; another portal's
                # adapter shares the runner but not the id space.
                if stop_at_source_ids and (stub.source, stub.source_id) in stop_at_source_ids:
                    # Page `page` is only partly new; hold the watermark where it was.
                    self._save(max(newest, page - 1), None)
                    return
                yield stub
            newest = max(newest, page)
            self._save(newest, listing)
            page += 1
            if len(bids) < self._page_size:
                return

    def _save(self, page: int, listing: dict[str, Any] | None) -> None:
        if hasattr(self._state, "save_page"):
            self._state.save_page(self.source, str(page), listing)
        else:
            self._state.save_cursor(self.source, str(page))

    def fetch_documents(self, stub: TenderStub) -> list[bytes]:
        raise NotImplementedError("document download runs in the parse queue task")


def content_hash(stub: TenderStub, doc_hashes: list[str]) -> str:
    material = json.dumps(
        [
            stub.title,
            stub.department,
            stub.category,
            stub.state,
            stub.deadline,
            stub.tender_value_inr,
            sorted(doc_hashes),
        ],
        sort_keys=True,
    )
    return hashlib.sha256(material.encode()).hexdigest()


def _bid_hash(bid: dict) -> str:
    payload = {k: v for k, v in bid.items() if k != "_highlight"}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def doc_hash(data: bytes) -> str:
    """sha256 of one downloaded document; the identity that detects a replaced PDF."""
    return hashlib.sha256(data).hexdigest()


def _q(obj: dict) -> str:
    from urllib.parse import quote

    return quote(json.dumps(obj))


def _parse_bids(data: dict) -> list[dict]:
    docs = data.get("data", {}).get("docs", []) if isinstance(data, dict) else []
    out = []
    for doc in docs:
        if "bid_id" not in doc and "doc_id" not in doc:
            continue
        out.append(doc)
    return out


def _to_stub(bid: dict) -> TenderStub:
    bids_id = str(bid.get("bid_id") or bid.get("doc_id"))
    return TenderStub(
        source="gem",
        source_id=bids_id,
        title=str(bid.get("bd_title") or bid.get("category_name") or bids_id),
        raw_url=f"{BASE}/showbidDocument/{bid.get('doc_id', bids_id)}",
        department=bid.get("ba_official_details_deptname"),
        category=bid.get("category_name"),
        state=bid.get("state_name"),
        deadline=str(bid.get("end_date")) if bid.get("end_date") else None,
        tender_value_inr=None,
    )


def default_adapter(
    per_minute: int = 12, user_agent: str | None = None
) -> GemAdapter:
    # Settings win over these defaults; settings.crawler_* exists precisely so a portal
    # tightening its limits needs no redeploy.
    from tender_intel.config import get_settings

    settings = get_settings()
    return GemAdapter(
        PoliteClient(
            RateLimiter(per_minute),
            user_agent=user_agent or settings.crawler_user_agent,
            allow_disallowed=not settings.crawler_robots_allow,
        )
    )
