from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal

_NORM = re.compile(r"\s+")


def normalize(text: str) -> str:
    # PyMuPDF breaks every line, so a span quoted as one sentence never matches page
    # text byte-for-byte. Whichever whitespace the LLM kept (or dropped around a line
    # break) must not decide whether a real citation counts as fabricated.
    return _NORM.sub("", text).lower()


def span_is_grounded(span: str, page_text: str) -> bool:
    if not span.strip():
        return False
    return normalize(span) in normalize(page_text)


def check_deadline(value: datetime, now: datetime) -> list[str]:
    problems = []
    if value <= now:
        problems.append(f"deadline {value.isoformat()} is not in the future")
    if value > now + timedelta(days=365):
        problems.append(f"deadline {value.isoformat()} is more than a year away")
    return problems


def check_emd(emd: Decimal, tender_value: Decimal | None) -> list[str]:
    if emd < 0:
        return ["EMD is negative"]
    # A stated value of 0 means "value not disclosed", not "worth nothing"; comparing
    # against it would flag every EMD on those tenders.
    if tender_value is not None and tender_value > 0 and emd > tender_value:
        return [f"EMD {emd} exceeds tender value {tender_value}"]
    return []


def check_turnover(amount: Decimal | None, years: int | None) -> list[str]:
    problems = []
    if amount is not None and not (Decimal("1e4") <= amount <= Decimal("1e10")):
        problems.append(f"turnover requirement {amount} outside plausible range")
    if years is not None and not (1 <= years <= 5):
        problems.append(f"turnover period {years} years outside 1-5")
    return problems


def check_oem(required: bool, span: str) -> list[str]:
    if not required:
        return []
    lowered = span.lower()
    if not any(k in lowered for k in ("oem", "authoris", "manufacturer")):
        return ["OEM authorisation required but span does not mention OEM/manufacturer"]
    return []


def check_exemptions(exemptions: list[str], span: str) -> list[str]:
    problems = []
    lowered = span.lower()
    for word in ("mse", "msme", "startup", "exempt"):
        if word not in lowered and any(word in e.lower() for e in exemptions):
            problems.append(f"exemption '{word}' claimed but not present in span")
    return problems
