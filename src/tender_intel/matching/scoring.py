from __future__ import annotations

from tender_intel.matching.engine import (
    VERDICT_ELIGIBLE,
    VERDICT_GAPS,
    VERDICT_INELIGIBLE,
    VERDICT_UNKNOWN,
)
from tender_intel.matching.rules import RuleResult

# Weight of each verdict in the ranking score. The score is the share of checks that
# came back positive, so a 20-item tender and a 3-item tender are comparable, and a
# verdict never overrides a lower-scored tender of the same verdict unjustifiably.
VERDICT_BASE = {
    VERDICT_ELIGIBLE: 0.75,
    VERDICT_GAPS: 0.5,
    VERDICT_UNKNOWN: 0.25,
    VERDICT_INELIGIBLE: 0.0,
}

# Only these verdicts are worth an email: an ineligible tender is not actionable and an
# unknown one is a "verify it yourself" nudge, which belongs in the dashboard not a digest.
ALERTABLE_VERDICTS = frozenset({VERDICT_ELIGIBLE, VERDICT_GAPS})
ALERT_MIN_SCORE = 0.5


def score(verdict: str, results: list[RuleResult]) -> float:
    """0.0-1.0. Verdict sets the band, passed checks move the score inside it.
    Deterministic and pure so the same inputs always rank the same way."""
    base = VERDICT_BASE.get(verdict, 0.0)
    decided = [r for r in results if not r.undetermined]
    if not decided:
        return base
    passed = sum(1 for r in decided if r.passed) / len(decided)
    return base + (0.25 * passed)


def should_alert(verdict: str, match_score: float) -> bool:
    return verdict in ALERTABLE_VERDICTS and match_score >= ALERT_MIN_SCORE
