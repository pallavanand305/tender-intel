from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

import httpx
import structlog

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class TenderStub:
    source: str
    source_id: str
    title: str
    raw_url: str
    department: str | None = None
    category: str | None = None
    state: str | None = None
    deadline: str | None = None
    tender_value_inr: str | None = None
    documents: list[str] = field(default_factory=list)


class PortalAdapter(Protocol):
    source: str

    def list_tenders(
        self,
        since: date,
        cursor: str | None,
        stop_at_source_ids: set[tuple[str, str]] | None = None,
    ) -> AsyncIterator[TenderStub]: ...

    def fetch_documents(self, stub: TenderStub) -> list[bytes]: ...


class RobotsDisallowed(RuntimeError):
    pass


class RateLimiter:
    """Token bucket per domain. In production the bucket lives in Redis so every
    worker replica shares the same budget; this in-process version has the same
    interface so the adapter code does not change."""

    def __init__(self, per_minute: int, burst: int | None = None) -> None:
        self.per_minute = per_minute
        self.burst = burst or max(1, per_minute)
        self._tokens: dict[str, float] = {}
        self._updated: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, domain: str) -> None:
        async with self._lock:
            now = time.monotonic()
            tokens = self._tokens.get(domain, float(self.burst))
            last = self._updated.get(domain, now)
            tokens = min(float(self.burst), tokens + (now - last) * self.per_minute / 60.0)
            if tokens < 1.0:
                wait = (1.0 - tokens) * 60.0 / self.per_minute
                self._updated[domain] = now
                self._tokens[domain] = tokens
            else:
                self._tokens[domain] = tokens - 1.0
                self._updated[domain] = now
                return
        await asyncio.sleep(wait)
        await self.acquire(domain)


class PoliteClient:
    """httpx wrapper that checks robots.txt before the first request to a host and
    refuses to fetch disallowed paths instead of silently ignoring robots rules."""

    def __init__(
        self, limiter: RateLimiter, user_agent: str, allow_disallowed: bool = False
    ) -> None:
        self._limiter = limiter
        self._allow_disallowed = allow_disallowed
        self._robots: dict[str, str | None] = {}
        self._client = httpx.AsyncClient(
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(30.0),
            follow_redirects=True,
        )

    async def __aenter__(self) -> PoliteClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def _robots_for(self, url: str) -> str | None:
        host = httpx.URL(url).host
        if host in self._robots:
            return self._robots[host]
        await self._limiter.acquire(host)
        try:
            resp = await self._client.get(f"https://{host}/robots.txt")
            body = resp.text if resp.status_code == 200 else None
        except httpx.HTTPError:
            body = None
        self._robots[host] = body
        return body

    async def get(self, url: str) -> httpx.Response:
        host = httpx.URL(url).host
        robots = await self._robots_for(url)
        if robots and _path_disallowed(robots, httpx.URL(url).path) and not self._allow_disallowed:
            log.warning("robots_disallowed", url=url)
            raise RobotsDisallowed(url)
        await self._limiter.acquire(host)
        return await self._client.get(url)


def _path_disallowed(robots_txt: str, path: str, agent: str = "*") -> bool:
    path = path.split("?", 1)[0]
    applies = False
    best_len = -1
    best_disallow = False
    for raw in robots_txt.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            # Crawlers match group names case-insensitively and treat product tokens
            # such as "TenderIntelBot/0.1" as belonging to the "*" group.
            name = value.lower()
            applies = name == agent.lower() or name.startswith("*")
        elif key == "allow" and applies:
            if path.startswith(value) and len(value) > best_len:
                best_len, best_disallow = len(value), False
        elif key == "disallow" and applies and value:
            if path.startswith(value) and len(value) > best_len:
                best_len, best_disallow = len(value), True
    return best_disallow
