import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tender_intel.matching.engine import (  # noqa: E402
    VERDICT_ELIGIBLE,
    VERDICT_GAPS,
    VERDICT_INELIGIBLE,
    VERDICT_UNKNOWN,
)
from tender_intel.matching.rules import RuleResult  # noqa: E402
from tender_intel.matching.scoring import ALERT_MIN_SCORE, score, should_alert  # noqa: E402


def _ok(rule: str = "turnover") -> RuleResult:
    return RuleResult(rule=rule, passed=True, requirement="r", have="h")


def _fail(rule: str = "turnover") -> RuleResult:
    return RuleResult(rule=rule, passed=False, requirement="r", have="h")


def test_verdict_bands_are_ordered():
    assert score(VERDICT_ELIGIBLE, [_ok()]) > score(VERDICT_GAPS, [_ok()])
    assert score(VERDICT_GAPS, [_ok()]) > score(VERDICT_UNKNOWN, [_ok()])
    assert score(VERDICT_UNKNOWN, [_ok()]) > score(VERDICT_INELIGIBLE, [_ok()])


def test_score_is_bounded():
    assert score(VERDICT_ELIGIBLE, [_ok(), _ok()]) <= 1.0
    assert score(VERDICT_INELIGIBLE, [_fail()]) >= 0.0


def test_more_passed_checks_scores_higher_within_a_verdict():
    mixed = score(VERDICT_GAPS, [_ok(), _ok(), _fail("doc:gst")])
    fewer = score(VERDICT_GAPS, [_ok(), _fail("doc:gst"), _fail("doc:pan")])
    assert mixed > fewer


def test_undetermined_checks_do_not_move_the_score():
    assert score(VERDICT_UNKNOWN, [_ok(), _ok()]) == score(VERDICT_UNKNOWN, [_ok()])


def test_no_decided_checks_falls_back_to_the_band():
    undetermined = [RuleResult(rule="state", passed=False, requirement="r", have="h", undetermined=True)]
    assert score(VERDICT_UNKNOWN, undetermined) == score(VERDICT_UNKNOWN, [])


def test_eligible_is_alertable_but_ineligible_and_unknown_are_not():
    assert should_alert(VERDICT_ELIGIBLE, 1.0)
    assert not should_alert(VERDICT_INELIGIBLE, 0.2)
    assert not should_alert(VERDICT_UNKNOWN, 0.4)


def test_gaps_alert_only_above_the_threshold():
    assert should_alert(VERDICT_GAPS, ALERT_MIN_SCORE)
    assert not should_alert(VERDICT_GAPS, ALERT_MIN_SCORE - 0.01)
