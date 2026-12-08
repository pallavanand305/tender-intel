from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class CompanyFacts:
    annual_turnover_inr: Decimal | None
    years_in_business: int | None
    udyam_no: str | None
    service_states: tuple[str, ...]
    doc_types: frozenset[str]  # e.g. {"turnover_cert", "gst", "iso9001"}


@dataclass(frozen=True)
class RequirementFacts:
    turnover_required_inr: Decimal | None
    experience_required_years: int | None
    required_doc_types: tuple[str, ...]
    state_restriction: tuple[str, ...]
    emd_exemptions: tuple[str, ...]


@dataclass(frozen=True)
class RuleResult:
    rule: str
    passed: bool
    requirement: str
    have: str
    waivable_by_msme: bool = False
    # True when the tender does not state the requirement, so it can neither pass nor
    # fail: the UI must say "not stated in the document", never "you qualify".
    undetermined: bool = False

    def gap(self) -> dict:
        gap = {
            "rule": self.rule,
            "requirement": self.requirement,
            "have": self.have,
        }
        if self.undetermined:
            gap["undetermined"] = True
        return gap


def evaluate(
    company: CompanyFacts, req: RequirementFacts, today: date
) -> list[RuleResult]:
    """Pure, deterministic hard rules. No LLM, no I/O. Every rule returns a result
    even when it passes, so the UI can show what was checked and what was not."""
    results: list[RuleResult] = []

    if req.turnover_required_inr is not None:
        have = company.annual_turnover_inr
        results.append(
            RuleResult(
                rule="turnover",
                passed=have is not None and have >= req.turnover_required_inr,
                requirement=f"turnover >= {req.turnover_required_inr}",
                have=f"{have}" if have is not None else "not provided",
            )
        )
    else:
        results.append(
            RuleResult(
                rule="turnover",
                passed=False,
                undetermined=True,
                requirement="turnover threshold not stated in document",
                have=f"{company.annual_turnover_inr}"
                if company.annual_turnover_inr is not None
                else "not provided",
            )
        )

    if req.experience_required_years is not None:
        years = company.years_in_business
        results.append(
            RuleResult(
                rule="experience",
                passed=years is not None and years >= req.experience_required_years,
                requirement=f"experience >= {req.experience_required_years} years",
                have=f"{years} years" if years is not None else "not provided",
            )
        )
    else:
        results.append(
            RuleResult(
                rule="experience",
                passed=False,
                undetermined=True,
                requirement="experience requirement not stated in document",
                have=f"{company.years_in_business} years"
                if company.years_in_business is not None
                else "not provided",
            )
        )

    if req.state_restriction:
        lowered = [s.strip().lower() for s in req.state_restriction]
        served = {s.strip().lower() for s in company.service_states}
        # "All states except Bihar": an exclusion list must not be read as an allow-list,
        # or a Bihar supplier would be told they qualify.
        excluded = {s.removeprefix("except").strip(" :") for s in lowered if s.startswith("except")}
        if excluded:
            results.append(
                RuleResult(
                    rule="state",
                    passed=not (excluded & served),
                    requirement=f"service outside {sorted(excluded)}",
                    have=f"{sorted(served)}",
                )
            )
        elif not served:
            # A restriction exists but the company never said where it serves: that is
            # missing evidence, not a pass and not a failure.
            results.append(
                RuleResult(
                    rule="state",
                    passed=False,
                    undetermined=True,
                    requirement=f"service in {sorted(lowered)}",
                    have="states not provided",
                )
            )
        else:
            allowed = set(lowered)
            results.append(
                RuleResult(
                    rule="state",
                    passed=bool(allowed & served),
                    requirement=f"service in {sorted(allowed)}",
                    have=f"{sorted(served)}",
                )
            )

    for doc_type in req.required_doc_types:
        if doc_type not in company.doc_types:
            results.append(
                RuleResult(
                    rule=f"doc:{doc_type}",
                    passed=False,
                    requirement=f"document {doc_type}",
                    have="missing",
                )
            )

    return results
