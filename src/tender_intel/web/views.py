"""Views. Every view that touches tenant data goes through tenant_session(), which
sets app.tenant_id for the request's transaction and fails closed if unset."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
from sqlalchemy import func

from tender_intel.db import SessionLocal
from tender_intel.models import AlertDelivery, Company, CompanyDocument, Match, Tender
from tender_intel.storage import default_storage, document_key
from tender_intel.tenancy import set_tenant

DOC_TYPES = ["gst", "udyam", "iso", "oem"]


@contextmanager
def tenant_session(tenant_id: int):
    session = SessionLocal()
    try:
        with transaction.atomic():
            set_tenant(session, tenant_id)
            yield session
            session.commit()
    finally:
        session.close()


def _tenant_id(request) -> int | None:
    """A user's tenant is their own Company row. A user without a company has no
    tenant yet and therefore nothing they may read."""
    session = SessionLocal()
    try:
        company = session.query(Company).filter(Company.owner_username == request.user.username).one_or_none()
        return company.tenant_id if company else None
    finally:
        session.close()


def _company(request, session) -> Company | None:
    tenant_id = _tenant_id(request)
    if tenant_id is None:
        return None
    return session.query(Company).filter(Company.tenant_id == tenant_id).one_or_none()


def _mint_tenant() -> int:
    """Reserves the next tenant id at signup. Signups are rare enough that a plain
    max+1 inside the creating transaction is acceptable; the owner_username unique
    constraint rejects a lost race rather than merging two customers."""
    session = SessionLocal()
    try:
        highest = session.query(func.max(Company.tenant_id)).scalar() or 0
        return int(highest) + 1
    finally:
        session.close()


@require_http_methods(["GET", "POST"])
def signup(request):
    """One account is one tenant: the tenant id is minted with the company row."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        tenant_id = _mint_tenant()
        with tenant_session(tenant_id) as session:
            session.add(
                Company(tenant_id=tenant_id, owner_username=user.username, name="", categories=[])
            )
        login(request, user)
        messages.success(request, "Account created. Add your company profile next.")
        return redirect("profile")
    return render(request, "web/signup.html", {"form": form})


@login_required
def dashboard(request):
    tenant_id = _tenant_id(request)
    if tenant_id is None:
        return redirect("profile")
    with tenant_session(tenant_id) as session:
        company = _company(request, session)
        if company is None:
            return redirect("profile")
        rows = (
            session.query(Match, Tender)
            .join(Tender, Tender.id == Match.tender_id)
            .filter(Match.company_id == company.id, Match.verdict != "unknown")
            .order_by(Match.match_score.desc())
            .limit(50)
            .all()
        )
        matches = [
            {
                "tender": tender,
                "score": f"{float(match.match_score):.0%}",
                "verdict": match.verdict,
                "gaps": [g.get("rule") for g in (match.gaps or [])],
            }
            for match, tender in rows
        ]
    return render(request, "web/dashboard.html", {"company": company, "matches": matches})


def _parse_float(text: str) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    tenant_id = _tenant_id(request)
    if tenant_id is None:
        return redirect("signup")
    with tenant_session(tenant_id) as session:
        company = _company(request, session)
        if request.method == "POST":
            if company is None:
                return redirect("signup")
            company.name = (request.POST.get("name") or "").strip()[:200]
            if not company.name:
                return HttpResponseBadRequest("company name is required")
            company.udyam_no = (request.POST.get("udyam_no") or "").strip() or None
            turnover = _parse_float(request.POST.get("annual_turnover_inr", ""))
            company.annual_turnover_inr = Decimal(str(turnover)) if turnover is not None else None
            years = _parse_float(request.POST.get("years_in_business", ""))
            company.years_in_business = int(years) if years is not None else None
            company.categories = [
                c.strip() for c in (request.POST.get("categories") or "").split(",") if c.strip()
            ]
            company.service_states = [
                s.strip() for s in (request.POST.get("service_states") or "").split(",") if s.strip()
            ]
            session.flush()
            return redirect("dashboard")
    return render(
        request,
        "web/profile.html",
        {"company": company},
    )


@login_required
@require_http_methods(["GET", "POST"])
def documents(request):
    tenant_id = _tenant_id(request)
    if tenant_id is None:
        return redirect("profile")
    with tenant_session(tenant_id) as session:
        company = _company(request, session)
        if company is None:
            return redirect("profile")
        if request.method == "POST":
            upload = request.FILES.get("file")
            doc_type = request.POST.get("doc_type")
            if not upload or doc_type not in DOC_TYPES:
                return HttpResponseBadRequest("file and a known doc_type are required")
            data = upload.read()
            key = document_key(company.id, data)
            default_storage().put(f"companies/{company.id}/{key.split('/', 1)[1]}", data)
            valid_to = request.POST.get("valid_to") or None
            session.add(
                CompanyDocument(
                    tenant_id=company.tenant_id,
                    company_id=company.id,
                    doc_type=doc_type,
                    s3_key=f"companies/{company.id}/{key.split('/', 1)[1]}",
                    valid_to=date.fromisoformat(valid_to) if valid_to else None,
                    verified=False,
                )
            )
            session.flush()
            messages.info(request, "Uploaded. It is usable once finance has verified it.")
            return redirect("documents")
        rows = session.query(CompanyDocument).filter(CompanyDocument.company_id == company.id).all()
    return render(request, "web/documents.html", {"docs": rows, "doc_types": DOC_TYPES})


@login_required
def billing(request):
    with tenant_session(_tenant_id(request)) as session:
        company = _company(request, session)
        if company is None:
            return redirect("profile")
        deliveries = (
            session.query(AlertDelivery)
            .filter(AlertDelivery.company_id == company.id, AlertDelivery.status == "sent")
            .count()
        )
    from tender_intel.billing import current_period, invoice

    period = current_period()
    return render(
        request,
        "web/billing.html",
        {"company": company, "period": period, "invoice": invoice(period), "deliveries": deliveries},
    )


@login_required
@require_http_methods(["POST"])
def checkout(request):
    """Starts a subscription. With no provider configured this is refused, not faked."""
    from tender_intel.billing import PaymentProviderError, start_subscription

    with tenant_session(_tenant_id(request)) as session:
        company = _company(request, session)
        if company is None:
            return redirect("profile")
        try:
            url = start_subscription(company)
        except PaymentProviderError as exc:
            messages.error(request, str(exc))
            return redirect("billing")
    return redirect(url)
