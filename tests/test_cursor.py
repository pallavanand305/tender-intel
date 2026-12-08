import asyncio
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tender_intel.ingestion.gem import (  # noqa: E402
    GemAdapter,
    InMemoryCursorStore,
    doc_hash,
)


def _bid(n: int) -> dict:
    return {
        "bid_id": f"B{n}",
        "doc_id": f"D{n}",
        "bd_title": f"Laptops {n}",
        "ba_official_details_deptname": "Dept",
        "category_name": "Laptop",
        "state_name": "Karnataka",
        "end_date": "2026-12-20T18:00:00+05:30",
    }


class FakeAdapter(GemAdapter):
    """Serves fixed pages and records which pages were fetched."""

    def __init__(self, pages: dict[int, list[dict]], state, page_size=2):
        super().__init__(client=None, page_size=page_size, state=state)  # type: ignore[arg-type]
        self._pages = pages
        self.fetched: list[int] = []

    async def _fetch_page(self, page):
        self.fetched.append(page)
        return self._pages.get(page, [])


def _walk(adapter, stop=None):
    async def run():
        return [s async for s in adapter.list_tenders(date.today(), None, stop)]

    return asyncio.run(run())


def test_cursor_is_persisted_after_a_full_walk():
    state = InMemoryCursorStore()
    pages = {1: [_bid(1), _bid(2)], 2: [_bid(3), _bid(4)]}
    _walk(FakeAdapter(pages, state))
    assert state.load_cursor("gem") == "2"


def test_second_run_starts_from_page_one_to_catch_new_bids():
    # Page 1 is where new bids appear, so a resumed crawl always re-reads it and then
    # stops at the first stored id; it never restarts at page 2 and skips new bids.
    state = InMemoryCursorStore()
    pages = {1: [_bid(1), _bid(2)], 2: [_bid(3), _bid(4)]}
    _walk(FakeAdapter(pages, state))
    second = FakeAdapter(pages, state)
    _walk(second, stop={("gem", "B1")})
    assert second.fetched == [1]
    assert state.load_cursor("gem") == "2"


def test_run_without_stored_ids_walks_every_page():
    state = InMemoryCursorStore()
    pages = {1: [_bid(1), _bid(2)], 2: [_bid(3), _bid(4)], 3: [_bid(5)]}
    stubs = _walk(FakeAdapter(pages, state))
    assert [s.source_id for s in stubs] == ["B1", "B2", "B3", "B4", "B5"]


def test_walk_with_stop_and_no_new_bids_yields_nothing():
    state = InMemoryCursorStore()
    pages = {1: [_bid(1), _bid(2)], 2: [_bid(3), _bid(4)]}
    _walk(FakeAdapter(pages, state))
    second = FakeAdapter(pages, state)
    assert _walk(second, stop={("gem", "B1"), ("gem", "B3")}) == []


def test_stop_on_a_later_page_keeps_the_final_watermark():
    state = InMemoryCursorStore()
    pages = {1: [_bid(1), _bid(2)], 2: [_bid(3), _bid(4)]}
    _walk(FakeAdapter(pages, state))
    second = FakeAdapter(pages, state)
    _walk(second, stop={("gem", "B3")})
    assert state.load_cursor("gem") == "2"


def test_doc_hash_is_sha256_of_the_bytes():
    import hashlib

    assert doc_hash(b"%PDF-1.4 x") == hashlib.sha256(b"%PDF-1.4 x").hexdigest()
    assert doc_hash(b"a") != doc_hash(b"b")
