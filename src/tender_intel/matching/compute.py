from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from tender_intel.extraction.schema import TenderExtraction as ExtractedFields
from tender_intel.matching.engine import assess, doc_type_for
from tender_intel.matching.rules import CompanyFacts, RequirementFacts, evaluate
from tender_intel.matching.scoring import score
from tender_intel.models import Company, Match, Tender, TenderExtraction

log = structlog.get_logger(__name__)


def company_facts(company: Company, session: Session) -> CompanyFacts:
    from tender_intel.models import CompanyDocument

    doc_rows = session.scalars(
        select(CompanyDocument).where(CompanyDocument.company_id == company.id)
    ).all()
    return CompanyFacts(
        annual_turnover_inr=company.annual_turnover_inr,
        years_in_business=company.years_in_business,
        udyam_no=company.udyam_no,
        service_states=tuple(company.service_states or ()),
        doc_types=frozenset(
            d.doc_type for d in doc_rows if d.verified and (d.valid_to is None or d.valid_to >= date.today())
        ),
    )


def requirement_facts(extraction: ExtractedFields) -> RequirementFacts:
    doc_types = tuple(
        t for t in (doc_type_for(doc.name) for doc in extraction.required_documents) if t is not None
    )
    # Only mention the state rule when the tender actually restricts states: an empty
    # list means all-India, so reporting "service in []" would fail every company.
    restriction = tuple(extraction.state_restriction) if extraction.state_restriction else ()
    return RequirementFacts(
        turnover_required_inr=extraction.turnover_requirement.amount_inr,
        experience_required_years=extraction.experience_requirement.years,
        required_doc_types=doc_types,
        state_restriction=restriction,
        emd_exemptions=tuple(extraction.emd_exemptions),
    )


def compute_match(
    session: Session,
    company: Company,
    tender: Tender,
    extraction_row: TenderExtraction,
    today: date | None = None,
) -> Match:
    """One (company, tender, extraction) -> one match row. Pure inputs, no I/O beyond
    the two reads the caller already holds, so a recompute is safe to run twice."""
    today = today or date.today()
    if extraction_row.status != "ok":
        # A needs_review extraction is never shown as fact; the verdict is unknown and
        # it can never be alerted on.
        verdict, gaps = "unknown", [
            {"rule": "extraction", "requirement": "trustworthy extraction", "have": extraction_row.status}
        ]
        match_score = 0.0
    else:
        extraction = ExtractedFields.model_validate(extraction_row.fields)
        facts = company_facts(company, session)
        req = requirement_facts(extraction)
        # evaluate() is pure and cheap; running it once and composing the verdict from
        # its results keeps the score and the verdict on the same rule set.
        results = evaluate(facts, req, today)
        verdict, gaps = assess(facts, req, today)
        match_score = score(verdict, results)

    row = session.scalar(
        select(Match).where(
            Match.company_id == company.id, Match.tender_id == tender.id
        )
    )
    if row is None:
        row = Match(company_id=company.id, tender_id=tender.id)
        session.add(row)
    row.match_score = Decimal(str(round(match_score, 3)))
    row.verdict = verdict
    row.gaps = gaps
    row.computed_at = datetime.now(UTC)
    return row


def recompute(session: Session, company_id: int | None = None, limit_tenders: int | None = None) -> int:
    """Recompute every open tender for one company, or every company when None.
    Commits once: a partial recompute would leave a torn ranking visible."""
    companies = session.scalars(
        select(Company).where(Company.id == company_id) if company_id else select(Company)
    ).all()
    today = date.today()
    count = 0
    for company in companies:
        stmt = (
            select(Tender, TenderExtraction)
            .join(TenderExtraction, TenderExtraction.tender_id == Tender.id)
            .where(Tender.status.in_(("open", "amended")))
        )
        if limit_tenders:
            stmt = stmt.limit(limit_tenders)
        for tender, extraction_row in session.execute(stmt).all():
            compute_match(session, company, tender, extraction_row, today)
            count += 1
    session.commit()
    return len(companies)


def to_facts_payload(row: TenderExtraction) -> dict[str, Any]:
    """What the matcher needs from an extraction row; used by the API and tests."""
    return {"status": row.status, "fields": row.fields}
