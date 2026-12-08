"""Semantic search over tender text. Qdrant is the store; embeddings come from the
configured provider. Both are optional: with no qdrant_url the index is a no-op and
matches are found by rules alone, which is the shipped default."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable
from typing import Protocol

import structlog
from sqlalchemy.orm import Session

from tender_intel.config import get_settings
from tender_intel.models import Tender

log = structlog.get_logger(__name__)

VECTOR_SIZE = 256


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]: ...


class HashingEmbedder:
    """Deterministic bag-of-words embedding: no network, no model download, and stable
    across processes. Good enough to rank tender text against a category query; swap
    for a hosted embedding model by implementing Embedder."""

    def __init__(self, size: int = VECTOR_SIZE) -> None:
        self.size = size

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.size
        for token in re.findall(r"[a-z0-9]+", text.lower()):
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            index = int.from_bytes(digest, "big") % self.size
            vector[index] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


def tender_text(tender: Tender) -> str:
    return " ".join(
        part for part in (tender.title, tender.department, tender.category, tender.state) if part
    )


def point_id(tender_id: int) -> int:
    return tender_id


def index_tenders(
    session: Session, tenders: Iterable[Tender], client=None, embedder: Embedder | None = None
) -> int:
    settings = get_settings()
    if client is None and settings.qdrant_url is None:
        return 0
    embedder = embedder or HashingEmbedder()
    if client is None:
        from qdrant_client import QdrantClient

        client = QdrantClient(url=settings.qdrant_url)
    _ensure_collection(client, settings.qdrant_collection)
    points = []
    for tender in tenders:
        points.append(
            {
                "id": point_id(tender.id),
                "vector": embedder.embed(tender_text(tender)),
                "payload": {
                    "tender_id": tender.id,
                    "title": tender.title,
                    "source": tender.source,
                    "source_id": tender.source_id,
                },
            }
        )
    if points:
        from qdrant_client.models import PointStruct

        client.upsert(
            collection_name=settings.qdrant_collection,
            points=[PointStruct(**p) for p in points],
        )
    return len(points)


def _ensure_collection(client, name: str) -> None:
    from qdrant_client.models import Distance, VectorParams

    existing = {c.name for c in client.get_collections().collections}
    if name not in existing:
        client.create_collection(
            collection_name=name, vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE)
        )


def search(query: str, client=None, embedder: Embedder | None = None, limit: int = 20) -> list[dict]:
    settings = get_settings()
    if client is None:
        if settings.qdrant_url is None:
            return []
        from qdrant_client import QdrantClient

        client = QdrantClient(url=settings.qdrant_url)
    embedder = embedder or HashingEmbedder()
    hits = client.search(
        collection_name=settings.qdrant_collection, query_vector=embedder.embed(query), limit=limit
    )
    return [{"tender_id": h.payload["tender_id"], "score": h.score, **h.payload} for h in hits]


def after_extraction(session: Session, tender: Tender, client=None) -> int:
    """Best-effort: a search index that is down must never fail an extraction."""
    try:
        return index_tenders(session, [tender], client=client)
    except Exception as exc:  # noqa: BLE001 - indexing is not on the critical path
        log.warning("qdrant_index_failed", tender_id=tender.id, error=str(exc))
        return 0
