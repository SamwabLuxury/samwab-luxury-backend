"""Chargebacks (build E74): Stripe's ``charge.dispute.*`` events are read, kept, shown to
finance in the admin, written to the audit log and emailed to finance."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from django.core import mail
from django.test import Client

from apps.money.payments.models import Dispute, StripeEvent
from apps.money.payments.providers import fake_provider
from apps.money.payments.providers.stripe import _dispute
from apps.platform.audit.models import AuditEvent
from apps.platform.core.money import Money
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import place_order
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db
URL = "/webhooks/stripe/"
DUE = datetime(2027, 1, 8, 23, 59, 59, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _finance(settings: Any) -> None:
    settings.FINANCE_ALERT_EMAIL = "finance@samwabluxury.com"


def deliver(client: Client, dispute_id: str, kind: str = "created", number: int = 1) -> Any:
    body = {
        "id": f"evt_dispute_{kind}_{number}",
        "object": "event",
        "type": f"charge.dispute.{kind}",
        "livemode": False,
        "created": 1795440000,
        "data": {"object": {"id": dispute_id, "object": "dispute", "status": "anything"}},
    }
    return client.post(URL, json.dumps(body), content_type="application/json")


def paid_and_disputed(**values: Any) -> tuple[Order, str]:
    order, _ = place_order()
    payment_id = order.payments.get().provider_payment_id
    fake_provider().set_status(payment_id, "succeeded")
    values.setdefault("evidence_due_by", DUE)
    return order, fake_provider().open_dispute(payment_id, **values).id


def test_a_new_chargeback_is_kept_audited_and_emailed_to_finance(
    client: Client, django_capture_on_commit_callbacks: Any
) -> None:
    order, dispute_id = paid_and_disputed(reason="product_not_received")

    with django_capture_on_commit_callbacks(execute=True):
        response = deliver(client, dispute_id)

    assert response.status_code == 200
    dispute = Dispute.objects.get()
    assert (dispute.provider_dispute_id, dispute.status, dispute.reason) == (
        dispute_id,
        "needs_response",
        "product_not_received",
    )
    assert dispute.payment.order == order
    assert dispute.evidence_due_by == DUE
    assert dispute.closed_at is None
    assert AuditEvent.objects.filter(
        action="payments.dispute.opened", object_id=dispute.pk
    ).exists()
    (email,) = mail.outbox
    assert email.to == ["finance@samwabluxury.com"]
    assert order.order_number in email.subject
    assert "the buyer says the piece didn't arrive" in email.body
    assert "Friday 08 January 2027, 17:59 (Chicago time)" in email.body
    assert order.buyer.email not in email.body  # no buyer details


def test_the_same_event_again_changes_nothing_and_sends_nothing(
    client: Client, django_capture_on_commit_callbacks: Any
) -> None:
    _, dispute_id = paid_and_disputed()
    with django_capture_on_commit_callbacks(execute=True):
        deliver(client, dispute_id)
        deliver(client, dispute_id, kind="updated")

    assert Dispute.objects.count() == 1
    assert len(mail.outbox) == 1


def test_stripe_decides_the_status_not_the_event(
    client: Client, django_capture_on_commit_callbacks: Any
) -> None:
    _, dispute_id = paid_and_disputed()
    with django_capture_on_commit_callbacks(execute=True):
        deliver(client, dispute_id)
    fake_provider().set_dispute_status(dispute_id, "under_review")
    with django_capture_on_commit_callbacks(execute=True):
        deliver(client, dispute_id, kind="updated")

    dispute = Dispute.objects.get()
    assert dispute.status == "under_review"
    assert AuditEvent.objects.filter(
        action="payments.dispute.changed", object_id=dispute.pk
    ).exists()
    assert len(mail.outbox) == 1  # nothing decided yet: no second email


@pytest.mark.parametrize(("status", "words"), [("won", "won"), ("lost", "lost")])
def test_finance_hears_when_it_is_decided(
    client: Client, django_capture_on_commit_callbacks: Any, status: str, words: str
) -> None:
    order, dispute_id = paid_and_disputed()
    with django_capture_on_commit_callbacks(execute=True):
        deliver(client, dispute_id)
    fake_provider().set_dispute_status(dispute_id, status)
    with django_capture_on_commit_callbacks(execute=True):
        deliver(client, dispute_id, kind="closed")
        deliver(client, dispute_id, kind="closed", number=2)  # Stripe may repeat it

    dispute = Dispute.objects.get()
    assert dispute.status == status
    assert dispute.closed_at is not None
    assert len(mail.outbox) == 2
    assert mail.outbox[1].subject == f"Chargeback on order {order.order_number}: {words}"


def test_a_dispute_on_a_payment_that_is_not_ours_is_ignored(client: Client) -> None:
    order, _ = place_order()
    fake_provider().set_status(order.payments.get().provider_payment_id, "succeeded")
    foreign = fake_provider().open_dispute(order.payments.get().provider_payment_id)
    fake_provider().disputes[foreign.id] = type(foreign)(
        id=foreign.id,
        status="needs_response",
        reason="general",
        amount=Money(100, "USD"),
        payment_id="pi_made_in_the_dashboard",
    )

    response = deliver(client, foreign.id)

    assert response.status_code == 200
    assert not Dispute.objects.exists()
    assert StripeEvent.objects.get().processed_at is not None


def test_no_email_without_a_finance_address(
    client: Client, settings: Any, django_capture_on_commit_callbacks: Any
) -> None:
    settings.FINANCE_ALERT_EMAIL = ""
    _, dispute_id = paid_and_disputed()

    with django_capture_on_commit_callbacks(execute=True):
        deliver(client, dispute_id)

    assert Dispute.objects.count() == 1
    assert mail.outbox == []


def test_if_stripe_cannot_be_read_stripe_is_asked_to_send_it_again(client: Client) -> None:
    _, dispute_id = paid_and_disputed()
    fake_provider().fail_next = True

    response = deliver(client, dispute_id)

    assert response.status_code == 502  # not 2xx: Stripe sends the event again later
    assert not Dispute.objects.exists()
    assert StripeEvent.objects.get().last_error


def test_stripe_s_dispute_is_read_into_ours() -> None:
    seen = _dispute(
        {
            "id": "du_1",
            "amount": 1250000,
            "currency": "usd",
            "payment_intent": "pi_1",
            "reason": "fraudulent",
            "status": "warning_needs_response",
            "evidence_details": {"due_by": 1799539199},
        }
    )
    assert seen.amount == Money(1250000, "USD")
    assert (seen.payment_id, seen.reason, seen.status) == (
        "pi_1",
        "fraudulent",
        "warning_needs_response",
    )
    assert seen.evidence_due_by == datetime.fromtimestamp(1799539199, tz=UTC)
    bare = _dispute({"id": "du_2", "amount": 1, "currency": "usd", "payment_intent": None})
    assert (bare.payment_id, bare.evidence_due_by) == ("", None)


@pytest.mark.parametrize("role", [roles.FINANCE, roles.SUPPORT])
def test_finance_and_support_see_chargebacks_in_the_admin(client: Client, role: str) -> None:
    _, dispute_id = paid_and_disputed()
    deliver(client, dispute_id)
    admin_login(client, make_staff("staff@samwab.com", role))

    page = client.get("/admin/payments/dispute/")

    assert page.status_code == 200
    assert "Chargebacks" in page.content.decode()
    assert "the card holder says" in page.content.decode()
