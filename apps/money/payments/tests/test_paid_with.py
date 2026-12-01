"""Build E27: how a payment was paid, in words, from Stripe's latest charge
("Paid today · Visa" on the order confirmed screen and the receipt)."""

from typing import Any

import pytest

from apps.money.payments.models import Payment
from apps.money.payments.providers.stripe import StripeProvider, paid_with
from apps.money.payments.tests.stripe_fakes import (
    WEBHOOK_SECRET,
    RecordingHTTPClient,
    payment_intent,
)
from apps.shop.orders.tests.helpers import buyer, place_order, stripe_says

pytestmark = pytest.mark.django_db


def charge(card: dict[str, Any] | None = None, kind: str = "card") -> dict[str, Any]:
    details: dict[str, Any] = {"type": kind}
    if card is not None:
        details["card"] = card
    return {"id": "ch_test_1", "object": "charge", "payment_method_details": details}


@pytest.mark.parametrize(
    ("latest_charge", "words"),
    [
        (charge({"brand": "visa", "wallet": None}), "Visa"),
        (charge({"brand": "amex"}), "American Express"),
        (charge({"brand": "mastercard", "wallet": {"type": "apple_pay"}}), "Apple Pay"),
        (charge({"brand": "visa", "wallet": {"type": "google_pay"}}), "Google Pay"),
        (charge({"brand": "visa", "wallet": {"type": "samsung_pay"}}), "Samsung pay"),
        (charge({"brand": "new_network"}), "New network"),
        (charge(kind="us_bank_account"), "Us bank account"),
        (charge(kind="link"), "Link"),
        ("ch_test_1", ""),  # not expanded: unknown
        (None, ""),  # not paid yet
    ],
)
def test_the_charge_says_how_it_was_paid(latest_charge: Any, words: str) -> None:
    assert paid_with(latest_charge) == words


def test_reading_a_payment_asks_for_its_latest_charge() -> None:
    http = RecordingHTTPClient(
        payment_intent(
            status="succeeded",
            amount_received=1250000,
            latest_charge=charge({"brand": "visa", "wallet": {"type": "apple_pay"}}),
        )
    )
    provider = StripeProvider(
        secret_key="sk_test_only",  # noqa: S106 (made up)
        webhook_secret=WEBHOOK_SECRET,
        http_client=http,
    )

    seen = provider.get_payment("pi_test_123")

    assert seen.paid_with == "Apple Pay"
    assert "expand[0]=latest_charge" in http.calls[0]["url"]


def test_the_payment_keeps_how_it_was_paid() -> None:
    order, _ = place_order(buyer())

    stripe_says(order, "succeeded", paid_with="Mastercard")

    assert Payment.objects.get().paid_with == "Mastercard"


def test_a_later_read_without_a_charge_does_not_forget_it() -> None:
    order, _ = place_order(buyer())
    stripe_says(order, "succeeded", paid_with="Visa")

    stripe_says(order, "succeeded", paid_with="")

    assert Payment.objects.get().paid_with == "Visa"
