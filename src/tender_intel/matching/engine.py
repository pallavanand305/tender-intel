from __future__ import annotations

from datetime import date

from tender_intel.matching.rules import (
    CompanyFacts,
    RequirementFacts,
    RuleResult,
    evaluate,
)

VERDICT_ELIGIBLE = "eligible"
VERDICT_GAPS = "eligible_with_gaps"
VERDICT_INELIGIBLE = "ineligible"
VERDICT_UNKNOWN = "unknown"

DOC_TYPE_KEYWORDS = {
    "turnover_cert": ("turnover", "annual turnover"),
    "gst": ("gst", "goods and services tax"),
    "pan": ("pan card", "permanent account number"),
    "udyam": ("udyam", "msme", "mse"),
    "experience": ("experience certificate", "completion certificate"),
    "oem": ("oem", "authoris", "manufacturer"),
    "iso": ("iso 9001", "iso"),
}

# Rules satisfied by an uploaded, verified company document. An unmet one of these is a
# gap the customer can close today; anything else unmet is a hard disqualifier.
DOC_ONLY_RULES = {
    "doc:turnover_cert",
    "doc:gst",
    "doc:pan",
    "doc:udyam",
    "doc:iso",
    "doc:experience",
    "doc:oem",
}


def doc_type_for(document_name: str) -> str | None:
    lowered = document_name.lower()
    for doc_type, keywords in DOC_TYPE_KEYWORDS.items():
        if any(k in lowered for k in keywords):
            return doc_type
    return None


def compose_verdict(results: list[RuleResult]) -> tuple[str, list[dict]]:
    """Hard-skill rules decide the verdict; documents only create gaps. An unmet
    non-document rule is ineligible; an unmet document rule with everything else
    passing is 'eligible_with_gaps', never 'ineligible'. A requirement the tender
    never stated makes the whole verdict 'unknown': we cannot tell the user they
    qualify, and we must not tell them they don't."""
    undetermined = [r for r in results if r.undetermined]
    hard_failures = [
        r for r in results if not r.passed and not r.undetermined and r.rule not in DOC_ONLY_RULES
    ]
    doc_gaps = [r for r in results if not r.passed and not r.undetermined and r.rule in DOC_ONLY_RULES]
    if hard_failures:
        return VERDICT_INELIGIBLE, [r.gap() for r in hard_failures] + [r.gap() for r in doc_gaps]
    if undetermined:
        return VERDICT_UNKNOWN, [r.gap() for r in undetermined] + [r.gap() for r in doc_gaps]
    if doc_gaps:
        return VERDICT_GAPS, [r.gap() for r in doc_gaps]
    return VERDICT_ELIGIBLE, []


def assess(
    company: CompanyFacts,
    req: RequirementFacts,
    today: date,
    extraction_missing_hard_fields: bool = False,
) -> tuple[str, list[dict]]:
    if extraction_missing_hard_fields:
        return VERDICT_UNKNOWN, [{"rule": "extraction", "requirement": "complete extraction", "have": "incomplete"}]
    return compose_verdict(evaluate(company, req, today))
