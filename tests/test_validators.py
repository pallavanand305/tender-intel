import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tender_intel.extraction.validators import (  # noqa: E402
    check_deadline,
    check_emd,
    check_exemptions,
    check_oem,
    check_turnover,
    span_is_grounded,
)

NOW = datetime(2026, 12, 8, 10, 0)


def test_span_grounded_across_whitespace():
    page = "Bid End Date/Time:\n   20-Dec-2026 18:00"
    assert span_is_grounded("Bid End Date/Time: 20-Dec-2026 18:00", page)


def test_span_not_present_is_rejected():
    page = "Bid End Date/Time: 20-Dec-2026"
    assert not span_is_grounded("Bid End Date/Time: 25-Dec-2026", page)


def test_deadline_valid_and_invalid():
    assert check_deadline(NOW + timedelta(days=10), NOW) == []
    assert check_deadline(NOW - timedelta(days=1), NOW)
    assert check_deadline(NOW + timedelta(days=400), NOW)


def test_emd_bounds():
    assert check_emd(Decimal("50000"), Decimal("2500000")) == []
    assert check_emd(Decimal("-1"), None)
    assert check_emd(Decimal("3000000"), Decimal("2500000"))


def test_turnover_plausibility():
    assert check_turnover(Decimal("10000000"), 3) == []
    assert check_turnover(Decimal("100"), 3)
    assert check_turnover(Decimal("10000000"), 9)


def test_oem_requires_mention():
    assert check_oem(True, "OEM Authorisation certificate required") == []
    assert check_oem(True, "Please submit documents")
    assert check_oem(False, "") == []


def test_exemption_must_be_quoted():
    assert check_exemptions(["MSE"], "MSE exemption as per MSE order") == []
    assert check_exemptions(["MSE"], "EMD: Rs 20000")


def test_emd_of_zero_is_valid():
    # Small-value tenders on GeM genuinely state NIL EMD; schema must accept 0.
    assert check_emd(Decimal("0"), Decimal("50000")) == []


def test_zero_tender_value_does_not_reject_any_emd():
    assert check_emd(Decimal("5000"), Decimal("0")) == []


def test_turnover_boundaries_are_inclusive():
    assert check_turnover(Decimal("10000"), 1) == []
    assert check_turnover(Decimal("10000000000"), 5) == []


def test_absent_turnover_values_pass_plausibility():
    assert check_turnover(None, None) == []


def test_oem_match_is_case_insensitive():
    assert check_oem(True, "OEM AUTHORISATION required") == []
    assert check_oem(True, "Manufacturer's Authorisation Form") == []
