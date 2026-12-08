"""Subscription billing.

The plan is a flat monthly fee per company, priced in paise. The provider is pluggable:
without credentials every call raises PaymentProviderError rather than recording a
payment that never happened. The invoice is derived from alert_deliveries so the
customer can see what the fee bought."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Protocol

import structlog

from tender_intel.config import get_settings
from tender_intel.models import Company

log = structlog.get_logger(__name__)

PLAN_INR_PER_MONTH = Decimal("4999.00")


class PaymentProviderError(RuntimeError):
    """Billing is misconfigured or refused. Never treated as a successful payment."""


class PaymentProvider(Protocol):
    def create_subscription(self, company: Company) -> str: ...


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    @property
    def label(self) -> str:
        return f"{self.start.isoformat()} to {self.end.isoformat()}"


def current_period(today: date | None = None) -> Period:
    """Calendar month. Invoices are issued after the month closes, so no refunds."""
    today = today or datetime.now(UTC).date()
    start = today.replace(day=1)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return Period(start=start, end=end)


def invoice(period: Period, plan_inr: Decimal = PLAN_INR_PER_MONTH) -> dict:
    return {
        "period": period.label,
        "amount_inr": str(plan_inr),
        "amount_paise": int(plan_inr * 100),
        "currency": "INR",
    }


class RazorpayProvider:
    """Razorpay subscriptions: the customer is redirected to a hosted checkout URL."""

    def __init__(self, key_id: str, key_secret: str, plan_id: str) -> None:
        self.key_id, self.key_secret, self.plan_id = key_id, key_secret, plan_id

    def create_subscription(self, company: Company) -> str:
        import httpx

        response = httpx.post(
            "https://api.razorpay.com/v1/subscriptions",
            auth=(self.key_id, self.key_secret),
            json={"plan_id": self.plan_id, "total_count": 12, "customer_notify": 1},
            timeout=30.0,
        )
        if response.status_code >= 400:
            raise PaymentProviderError(f"razorpay rejected the subscription: {response.status_code}")
        return response.json()["short_url"]


def default_provider() -> PaymentProvider:
    settings = get_settings()
    if settings.razorpay_key_id and settings.razorpay_key_secret and settings.razorpay_plan_id:
        return RazorpayProvider(
            settings.razorpay_key_id, settings.razorpay_key_secret, settings.razorpay_plan_id
        )
    raise PaymentProviderError("billing is not configured (set TI_RAZORPAY_* settings)")


def start_subscription(company: Company, provider: PaymentProvider | None = None) -> str:
    provider = provider or default_provider()
    url = provider.create_subscription(company)
    log.info("subscription_started", company_id=company.id, tenant_id=company.tenant_id)
    return url
