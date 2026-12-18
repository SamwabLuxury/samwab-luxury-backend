from django.urls import path

from apps.money.payments.api import payouts
from apps.money.payments.api.views import StripeWebhookView

app_name = "payments"

urlpatterns = [
    path("webhooks/stripe/", StripeWebhookView.as_view(), name="stripe-webhook"),
    # Build E58: S13, the seller's payout account and card on file.
    path("api/v1/sell/payouts/", payouts.PayoutSetupView.as_view(), name="payouts"),
    path(
        "api/v1/sell/payouts/account-link/",
        payouts.PayoutAccountLinkView.as_view(),
        name="payouts-account-link",
    ),
    path("api/v1/sell/payouts/card/", payouts.CardStartView.as_view(), name="payouts-card"),
    path(
        "api/v1/sell/payouts/card/done/", payouts.CardDoneView.as_view(), name="payouts-card-done"
    ),
]
