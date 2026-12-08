import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tender_intel.billing import (  # noqa: E402
    PLAN_INR_PER_MONTH,
    PaymentProviderError,
    current_period,
    default_provider,
    invoice,
    start_subscription,
)
from tender_intel.models import Company  # noqa: E402
from tender_intel.search import HashingEmbedder, point_id, tender_text  # noqa: E402


def test_period_is_the_calendar_month():
    period = current_period(date(2026, 12, 9))
    assert (period.start, period.end) == (date(2026, 12, 1), date(2027, 1, 1))
    assert current_period(date(2027, 1, 31)).end == date(2027, 2, 1)


def test_invoice_is_paise_exact():
    inv = invoice(current_period(date(2026, 12, 9)))
    assert inv["amount_paise"] == int(PLAN_INR_PER_MONTH * 100)
    assert inv["currency"] == "INR"


def test_unconfigured_billing_refuses_rather_than_pretending():
    with pytest.raises(PaymentProviderError):
        default_provider()


def test_start_subscription_uses_the_injected_provider():
    class Fake:
        def create_subscription(self, company):
            return "https://pay.example/sub/1"

    url = start_subscription(Company(tenant_id=1, name="Acme"), provider=Fake())
    assert url == "https://pay.example/sub/1"


def test_embedding_is_normalised_and_deterministic():
    embedder = HashingEmbedder(size=64)
    a = embedder.embed("laptop supply tender")
    b = embedder.embed("LAPTOP supply tender")
    assert a == b
    assert pytest.approx(1.0) == sum(v * v for v in a) ** 0.5


def test_similar_texts_score_higher_than_unrelated():
    embedder = HashingEmbedder(size=256)
    query = embedder.embed("laptop supply")

    def cosine(x, y):
        return sum(i * j for i, j in zip(x, y))

    laptop = embedder.embed("supply of laptop and desktop")
    unrelated = embedder.embed("civil road construction work")
    assert cosine(query, laptop) > cosine(query, unrelated)


def test_tender_text_skips_missing_fields():
    from tender_intel.models import Tender

    tender = Tender(source="gem", source_id="1", title="Laptops", department=None,
                    category="IT", state=None, raw_url="u", content_hash="h", doc_hashes=[])
    assert tender_text(tender) == "Laptops IT"
    assert point_id(5) == 5
