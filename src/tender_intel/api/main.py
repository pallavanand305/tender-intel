from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from tender_intel.db import get_session
from tender_intel.models import Match, Tender

app = FastAPI(title="Tender Intel API", version="0.1.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/tenders/{tender_id}")
def get_tender(tender_id: int, session: Session = Depends(get_session)) -> dict:
    tender = session.get(Tender, tender_id)
    if tender is None:
        # A 200 with {"error": ...} gets cached by proxies and rendered by clients as a
        # tender; a missing row is a 404.
        raise HTTPException(status_code=404, detail="tender not found")
    return {
        "id": tender.id,
        "title": tender.title,
        "department": tender.department,
        "deadline": tender.deadline,
        "raw_url": tender.raw_url,
        "status": tender.status,
    }


@app.get("/companies/{company_id}/matches")
def list_matches(
    company_id: int, limit: int = Query(20, ge=1, le=200), session: Session = Depends(get_session)
) -> list[dict]:
    rows = session.scalars(
        select(Match)
        .where(Match.company_id == company_id)
        .order_by(Match.match_score.desc())
        .limit(limit)
    )
    return [
        {"tender_id": m.tender_id, "score": float(m.match_score), "verdict": m.verdict, "gaps": m.gaps}
        for m in rows
    ]
