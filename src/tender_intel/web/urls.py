from __future__ import annotations

from django.contrib.auth.views import LoginView, LogoutView
from django.http import JsonResponse
from django.urls import path

from tender_intel.web import views


def healthz(request):
    """Liveness only: the process is up. Deliberately does not touch the database,
    so a slow or briefly unreachable DB cannot restart a healthy container."""
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("", views.dashboard, name="dashboard"),
    path("signup/", views.signup, name="signup"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("profile/", views.profile, name="profile"),
    path("documents/", views.documents, name="documents"),
    path("billing/", views.billing, name="billing"),
    path("billing/checkout/", views.checkout, name="checkout"),
]
