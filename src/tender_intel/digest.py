"""Daily digest. One email per company per day, listing every alertable match it has
not already been sent. alert_deliveries is the ledger: a row is inserted as 'queued'
before sending and flipped to 'sent', so a crash mid-send cannot mail twice (the
unique key rejects the second insert)."""

from __future__ import annotations

import smtplib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tender_intel.matching.scoring import should_alert
from tender_intel.models import AlertDelivery, Company, Match, Tender, TenderExtraction

log = structlog.get_logger(__name__)

CHANNEL = "email"


class Sender(Protocol):
    def send(self, message: EmailMessage) -> str: ...


@dataclass
class DigestItem:
    tender: Tender
    match: Match
    extraction_id: int


def alertable_items(session: Session, company: Company) -> list[DigestItem]:
    """Matches that should be mailed and have a trustworthy extraction behind them."""
    rows = session.execute(
        select(Match, Tender, TenderExtraction)
        .join(Tender, Tender.id == Match.tender_id)
        .join(TenderExtraction, TenderExtraction.tender_id == Tender.id)
        .where(Match.company_id == company.id)
        .where(Tender.status.in_(("open", "amended")))
    ).all()
    items: list[DigestItem] = []
    for match, tender, extraction in rows:
        if extraction.status != "ok":
            continue
        if not should_alert(match.verdict, float(match.match_score)):
            continue
        items.append(DigestItem(tender=tender, match=match, extraction_id=extraction.id))
    items.sort(key=lambda i: float(i.match.match_score), reverse=True)
    return items


def already_sent(session: Session, company_id: int, day: date) -> set[tuple[int, int]]:
    rows = session.scalars(
        select(AlertDelivery).where(
            AlertDelivery.company_id == company_id,
            AlertDelivery.digest_date == day,
            AlertDelivery.status.in_(("queued", "sent")),
        )
    ).all()
    return {(r.tender_id, r.extraction_id) for r in rows}


def deliver(session: Session, company: Company, day: date) -> list[DigestItem]:
    """Insert the ledger rows for this company's new items. Returns what was claimed.
    Caller sends, then marks them; a claim that is never marked stays 'queued' and is
    treated as sent by already_sent, so the user gets one email per day at most."""
    sent = already_sent(session, company.id, day)
    claimed: list[DigestItem] = []
    for item in alertable_items(session, company):
        if (item.tender.id, item.extraction_id) in sent:
            continue
        session.add(
            AlertDelivery(
                tenant_id=company.tenant_id,
                company_id=company.id,
                tender_id=item.tender.id,
                extraction_id=item.extraction_id,
                channel=CHANNEL,
                digest_date=day,
                status="queued",
            )
        )
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            log.info("digest_duplicate_claim", company_id=company.id, tender_id=item.tender.id)
            continue
        claimed.append(item)
    return claimed


def render(company: Company, items: list[DigestItem], day: date) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = f"{len(items)} tender{'s' if len(items) != 1 else ''} for {company.name} ({day})"
    message["To"] = f"{company.name} <digest@example.invalid>"
    lines = [f"Hello {company.name},", "", f"New tenders matching your profile on {day}:", ""]
    for item in items:
        t = item.tender
        lines += [
            f"{float(item.match.match_score):.0%}  [{item.match.verdict}] {t.title}",
            f"      {t.department or 'department not listed'} | deadline {t.deadline or 'not listed'}",
            f"      {t.raw_url}",
        ]
        if item.match.gaps:
            lines.append("      gaps: " + ", ".join(str(g.get("rule")) for g in item.match.gaps))
        lines.append("")
    message.set_content("\n".join(lines))
    return message


class SmtpSender:
    def __init__(self, host: str, port: int, user: str | None, password: str | None) -> None:
        self.host, self.port, self.user, self.password = host, port, user, password

    def send(self, message: EmailMessage) -> str:
        with smtplib.SMTP(self.host, self.port, timeout=30) as smtp:
            smtp.starttls()
            if self.user:
                smtp.login(self.user, self.password or "")
            smtp.send_message(message)
        return "smtp"


class OutboxSender:
    """Writes .eml files to a directory. Used in dev and tests: verifiable without a
    mail server, and the same code path as SMTP apart from the transport."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def send(self, message: EmailMessage) -> str:
        self.root.mkdir(parents=True, exist_ok=True)
        stem = message["Subject"].replace("/", "-")[:80]
        path = self.root / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%f')}_{stem}.eml"
        path.write_bytes(bytes(message))
        return str(path)


def send_company_digests(
    session: Session,
    send: Callable[[EmailMessage], str],
    day: date | None = None,
    company_id: int | None = None,
) -> dict:
    day = day or date.today()
    companies = session.scalars(
        select(Company).where(Company.id == company_id) if company_id else select(Company)
    ).all()
    mailed = 0
    items_sent = 0
    for company in companies:
        claimed = deliver(session, company, day)
        if not claimed:
            session.commit()
            continue
        try:
            provider_id = send(render(company, claimed, day))
        except Exception as exc:  # noqa: BLE001 - one bad address must not stop the rest
            log.error("digest_send_failed", company_id=company.id, error=str(exc))
            for item in claimed:
                row = session.scalar(
                    select(AlertDelivery).where(
                        AlertDelivery.company_id == company.id,
                        AlertDelivery.tender_id == item.tender.id,
                        AlertDelivery.extraction_id == item.extraction_id,
                        AlertDelivery.channel == CHANNEL,
                        AlertDelivery.digest_date == day,
                    )
                )
                if row is not None:
                    row.status = "failed"
                    row.error = str(exc)
            session.commit()
            continue
        for item in claimed:
            row = session.scalar(
                select(AlertDelivery).where(
                    AlertDelivery.company_id == company.id,
                    AlertDelivery.tender_id == item.tender.id,
                    AlertDelivery.extraction_id == item.extraction_id,
                    AlertDelivery.channel == CHANNEL,
                    AlertDelivery.digest_date == day,
                )
            )
            if row is not None:
                row.status = "sent"
                row.sent_at = datetime.now(UTC)
                row.provider_id = provider_id
        session.commit()
        mailed += 1
        items_sent += len(claimed)
    return {"companies": mailed, "items": items_sent, "day": str(day)}
