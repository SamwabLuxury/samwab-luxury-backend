"""Refunds from the admin (build E33): whole order, chosen pieces or an amount, for
finance staff and superusers; pending until Stripe confirms (decision D1); pieces back
on sale or kept off, as staff choose; the "refund sent" email (Figma Email 06)."""

import json
from typing import Any

import pytest
from django.core import mail
from django.test import Client, TestCase

from apps.inventory.pieces.enums import CustodyStatus
from apps.money.payments import services as payments
from apps.money.payments.exceptions import PaymentProviderError
from apps.money.payments.models import Refund
from apps.money.payments.providers import fake_provider
from apps.platform.audit.models import AuditEvent
from apps.platform.core import jobs
from apps.shop.listings.enums import ListingStatus
from apps.shop.listings.models import Listing
from apps.shop.orders import courier, refunds
from apps.shop.orders.enums import OrderStatus
from apps.shop.orders.exceptions import (
    AlreadyRefundedError,
    CannotRelistError,
    NoPiecesChosenError,
    OrderNotRefundableError,
    PieceAlreadyRefundedError,
    RefundAmountInvalidError,
    RefundReasonRequiredError,
)
from apps.shop.orders.models import Order, OrderItem, OrderRefund
from apps.shop.orders.tests.helpers import buyer, live_listing, place_order, stripe_says
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db

PRICE = 1_250_000  # $12,500, make_listing's default


@pytest.fixture(autouse=True)
def _site(settings: Any) -> None:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    settings.MY_VAULT_URL = "https://samwabluxury.com/my-vault"


@pytest.fixture
def finance() -> Any:
    return make_staff("fin@samwab.com", roles.FINANCE)


def paid(bag: int = 1, *, tax_minor: int = 0) -> Order:
    """A paid order for ``bag`` pieces; with ``tax_minor`` its sales tax is that much."""
    listings = [live_listing() for _ in range(bag)]
    order, _ = place_order(buyer(), bag=listings)
    stripe_says(order, "succeeded")
    if tax_minor:
        Order.objects.filter(pk=order.pk).update(
            tax_minor=tax_minor, total_minor=order.subtotal_minor + tax_minor
        )
    order.refresh_from_db()
    assert order.status == OrderStatus.PAID
    mail.outbox.clear()
    return order


def items(order: Order) -> list[OrderItem]:
    return list(order.items.order_by("position"))


def refund(order: Order, by: Any, **fields: Any) -> OrderRefund:
    """Refund, running what waits for the commit (the email) as the live site would."""
    fields.setdefault("scope", "whole")
    fields.setdefault("reason", "changed_mind")
    with TestCase.captureOnCommitCallbacks(execute=True):
        return refunds.refund_order(order, by=by, **fields)


def stripe_refund_says(made: OrderRefund, status: str, **fields: Any) -> None:
    """Act as Stripe moving the refund, then telling us (webhook or job)."""
    fake_provider().set_refund_status(made.money_back.provider_refund_id, status, **fields)
    with TestCase.captureOnCommitCallbacks(execute=True):
        payments.refund_changed(made.money_back.provider_refund_id, source="test")


# ---------- the whole order ----------


def test_a_whole_refund_gives_everything_back_and_closes_the_order(finance: Any) -> None:
    order = paid(tax_minor=128_125)

    made = refund(order, finance)

    order.refresh_from_db()
    assert made.amount_minor == order.total_minor == PRICE + 128_125
    assert made.tax_minor == 128_125
    assert made.money_back.amount_minor == order.total_minor
    assert made.money_back.status == "succeeded"
    assert order.status == OrderStatus.REFUNDED
    assert all(not item.holds_listing and item.refund == made for item in items(order))
    assert AuditEvent.objects.filter(
        action="orders.orderrefund.refunded", object_id=made.pk
    ).exists()


def test_the_buyer_gets_the_refund_sent_email(finance: Any) -> None:
    order = paid()

    refund(order, finance)

    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == [order.buyer.email]
    assert message.subject == "You’ve been refunded $12,500.00"
    html = message.alternatives[0][0]  # type: ignore[attr-defined]
    assert "You’ve been refunded." in html
    assert f"Refund · order {order.order_number}" in html
    assert 'href="https://samwabluxury.com/my-vault"' in html and "Back to My Vault" in html
    assert "5 to 10 working days" in message.body
    assert "SAMWAB" in html and "onrender" not in html


# ---------- pending until Stripe confirms (D1) ----------


def test_a_pending_refund_changes_nothing_until_stripe_confirms(finance: Any) -> None:
    order = paid()
    fake_provider().refund_status_next = "pending"

    made = refund(order, finance)

    order.refresh_from_db()
    assert made.money_back.status == "pending"
    assert order.status == OrderStatus.PAID
    assert mail.outbox == []
    stripe_refund_says(made, "succeeded")
    order.refresh_from_db()
    assert order.status == OrderStatus.REFUNDED
    assert len(mail.outbox) == 1


def test_the_jobs_catch_a_refund_stripe_never_told_us_about(finance: Any) -> None:
    order = paid()
    fake_provider().refund_status_next = "pending"
    made = refund(order, finance)
    fake_provider().set_refund_status(made.money_back.provider_refund_id, "succeeded")

    with TestCase.captureOnCommitCallbacks(execute=True):
        report = {row["job"]: row for row in jobs.run_all(30)}

    assert report["check_waiting_refunds"]["counts"] == {"checked": 1, "left": 0}
    order.refresh_from_db()
    assert order.status == OrderStatus.REFUNDED
    assert len(mail.outbox) == 1


def test_a_stripe_refund_event_moves_it(client: Client, finance: Any, settings: Any) -> None:
    order = paid()
    fake_provider().refund_status_next = "pending"
    made = refund(order, finance)
    fake_provider().set_refund_status(made.money_back.provider_refund_id, "succeeded")
    event = {
        "id": "evt_refund_1",
        "type": "refund.updated",
        "livemode": False,
        "data": {"object": {"id": made.money_back.provider_refund_id}},
    }

    response = client.post("/webhooks/stripe/", json.dumps(event), content_type="application/json")

    assert response.status_code == 200
    order.refresh_from_db()
    assert order.status == OrderStatus.REFUNDED


def test_a_failed_refund_frees_the_pieces_to_try_again(finance: Any) -> None:
    order = paid()
    fake_provider().refund_status_next = "pending"
    made = refund(order, finance)

    stripe_refund_says(made, "failed", failure_reason="expired_or_canceled_card")

    order.refresh_from_db()
    assert order.status == OrderStatus.PAID
    assert refunds.left_to_refund(order) == order.total_minor
    assert AuditEvent.objects.filter(action="orders.orderrefund.refund_failed").exists()
    assert mail.outbox == []
    fake_provider().refund_status_next = "succeeded"
    again = refund(order, finance)  # a new key: the count moved on
    assert again.money_back.provider_refund_id != made.money_back.provider_refund_id
    order.refresh_from_db()
    assert order.status == OrderStatus.REFUNDED


# ---------- chosen pieces ----------


def test_one_piece_of_a_bag_takes_its_price_and_tax_share(finance: Any) -> None:
    order = paid(bag=2, tax_minor=256_251)  # an odd cent, to test the rounding
    first, second = items(order)

    one = refund(order, finance, scope="pieces", item_ids=[str(first.pk)])

    assert one.amount_minor == PRICE + 128_126  # round(256251 / 2)
    order.refresh_from_db()
    assert order.status == OrderStatus.PAID  # half of it is still hers
    two = refund(order, finance, scope="pieces", item_ids=[str(second.pk)])
    assert two.amount_minor == order.total_minor - one.amount_minor  # the rest, to the cent
    assert one.tax_minor + two.tax_minor == 256_251
    order.refresh_from_db()
    assert order.status == OrderStatus.REFUNDED
    assert len(mail.outbox) == 2


def test_a_piece_cannot_be_refunded_twice(finance: Any) -> None:
    order = paid(bag=2)
    first = items(order)[0]
    refund(order, finance, scope="pieces", item_ids=[str(first.pk)])

    with pytest.raises(PieceAlreadyRefundedError):
        refund(order, finance, scope="pieces", item_ids=[str(first.pk)])
    with pytest.raises(NoPiecesChosenError):
        refund(order, finance, scope="pieces", item_ids=[])


# ---------- an amount ----------


def test_a_goodwill_amount_leaves_the_order_hers(finance: Any) -> None:
    order = paid(tax_minor=100_000)

    made = refund(order, finance, scope="amount", amount_minor=8_000, reason="goodwill")

    order.refresh_from_db()
    assert made.amount_minor == 8_000
    assert made.tax_minor == 100_000 * 8_000 // order.total_minor
    assert order.status == OrderStatus.PAID
    assert not made.items.exists()
    assert refunds.left_to_refund(order) == order.total_minor - 8_000
    assert mail.outbox[0].subject == "You’ve been refunded $80.00"


@pytest.mark.parametrize("amount", [None, 0, 1_350_001])
def test_an_amount_must_be_within_what_is_left(finance: Any, amount: int | None) -> None:
    order = paid(tax_minor=100_000)  # total $13,500.00

    with pytest.raises(RefundAmountInvalidError) as refused:
        refund(order, finance, scope="amount", amount_minor=amount)

    assert "$13,500.00" in refused.value.message
    assert not OrderRefund.objects.exists()


# ---------- the pieces afterwards ----------


def test_staff_choose_which_pieces_go_back_on_sale(finance: Any) -> None:
    order = paid(bag=2)
    back, kept = items(order)

    refund(order, finance, relist_ids=[str(back.pk)])

    again = Listing.objects.filter(piece=back.piece, status=ListingStatus.LIVE).get()
    assert again.pk != back.listing_id and again.ask_minor == back.listing.ask_minor
    back.refresh_from_db()
    assert back.relisted_at is not None
    assert not Listing.objects.filter(piece=kept.piece, status=ListingStatus.LIVE).exists()
    kept.listing.refresh_from_db()
    assert kept.listing.status == ListingStatus.SOLD  # off the shop until staff publish it


def test_a_piece_back_on_sale_waits_for_stripe(finance: Any) -> None:
    order = paid()
    item = items(order)[0]
    fake_provider().refund_status_next = "pending"

    made = refund(order, finance, relist_ids=[str(item.pk)])

    assert not Listing.objects.filter(piece=item.piece, status=ListingStatus.LIVE).exists()
    stripe_refund_says(made, "succeeded")
    assert Listing.objects.filter(piece=item.piece, status=ListingStatus.LIVE).count() == 1
    payments.refund_changed(made.money_back.provider_refund_id, source="again")  # no change
    assert Listing.objects.filter(piece=item.piece).count() == 2  # sold + one new


def test_a_shipped_piece_cannot_go_back_on_sale(finance: Any) -> None:
    order = paid()
    item = items(order)[0]
    from datetime import timedelta

    from django.utils import timezone

    courier.book(
        order,
        by=order.buyer,
        carrier="DHL",
        tracking_number="JD1",
        collection_at=timezone.now() + timedelta(days=1),
        agent_name="Tunde",
    )
    courier.hand_over(order, by=make_staff("in@samwab.com"), agent_name="Tunde", seal_number="S1")
    order.refresh_from_db()
    item.piece.refresh_from_db()
    assert item.piece.custody_status == CustodyStatus.IN_TRANSIT

    with pytest.raises(CannotRelistError):
        refund(order, finance, relist_ids=[str(item.pk)])

    made = refund(order, finance)  # without putting it back on sale: fine
    order.refresh_from_db()
    assert made.amount_minor == order.total_minor
    assert order.status == OrderStatus.REFUNDED


# ---------- refused ----------


def test_only_paid_or_shipped_orders_can_be_refunded(finance: Any) -> None:
    waiting, _ = place_order(buyer())

    with pytest.raises(OrderNotRefundableError):
        refund(waiting, finance)


def test_a_refunded_order_has_nothing_left(finance: Any) -> None:
    order = paid()
    refund(order, finance)
    order.refresh_from_db()

    with pytest.raises(OrderNotRefundableError):
        refund(order, finance)


def test_everything_given_back_while_pending_leaves_nothing(finance: Any) -> None:
    order = paid()
    fake_provider().refund_status_next = "pending"
    refund(order, finance)

    with pytest.raises(AlreadyRefundedError):
        refund(order, finance)


@pytest.mark.parametrize(("reason", "note"), [("", ""), ("because", ""), ("other", "  ")])
def test_a_reason_is_needed(finance: Any, reason: str, note: str) -> None:
    with pytest.raises(RefundReasonRequiredError):
        refund(paid(), finance, reason=reason, note=note)


def test_stripe_unreachable_records_nothing(finance: Any) -> None:
    order = paid()
    fake_provider().fail_next = True

    with pytest.raises(PaymentProviderError):
        refund(order, finance)

    assert not OrderRefund.objects.exists() and not Refund.objects.exists()
    order.refresh_from_db()
    assert order.status == OrderStatus.PAID


def test_the_same_refund_asked_twice_reaches_stripe_once(finance: Any) -> None:
    """The key is the order, the count and the amount: a retry after a lost answer
    (the first call rolled back) gets Stripe's first refund, not a second."""
    order = paid()
    count = 1
    key = f"order-{order.pk}-refund-{count}-{order.total_minor}"
    first = fake_provider().refund_payment(
        order.payments.get().provider_payment_id,
        order.money(order.total_minor),
        idempotency_key=key,
    )

    made = refund(order, finance)

    assert made.money_back.provider_refund_id == first.id
    assert len(fake_provider().refunds) == 1


# ---------- the order API ----------


def test_the_buyer_sees_her_refunds(client: Client, finance: Any) -> None:
    order = paid(bag=2)
    first = items(order)[0]
    refund(order, finance, scope="pieces", item_ids=[str(first.pk)], reason="damaged")
    fake_provider().refund_status_next = "pending"
    refund(order, finance, scope="amount", amount_minor=5_000, reason="goodwill")
    client.force_login(order.buyer)

    data = client.get(f"/api/v1/orders/{order.pk}/").json()

    assert [r["status"] for r in data["refunds"]] == ["sent", "pending"]
    assert data["refunds"][0]["reason"] == "damaged"
    assert data["refunds"][0]["reason_label"] == "Damaged"
    assert data["refunds"][0]["listing_ids"] == [str(first.listing_id)]
    assert data["refunds"][1]["listing_ids"] == []
    assert data["refunded"] == {"amount": PRICE, "currency": "USD"}
    assert data["status"] == "paid"
    assert "refunded" not in [step["status"] for step in data["timeline"]]


def test_a_seller_does_not_see_the_buyers_refunds(client: Client, finance: Any) -> None:
    order = paid()
    refund(order, finance)
    seller = items(order)[0].seller
    client.force_login(seller)

    data = client.get(f"/api/v1/orders/{order.pk}/").json()

    assert "refunds" not in data and "refunded" not in data


# ---------- the admin ----------


def _refund_page(client: Client, order: Order, **typed: Any) -> Any:
    body = {"action": "refund", "_selected_action": [str(order.pk)], **typed}
    return client.post("/admin/orders/order/", body)


def test_finance_staff_refund_from_the_admin(client: Client, finance: Any) -> None:
    order = paid(bag=2)
    first = items(order)[0]
    admin_login(client, finance)

    page = _refund_page(client, order)
    html = page.content.decode()
    assert page.status_code == 200
    assert f"Refund order {order.order_number}" in html
    assert first.piece.title in html and "Put back on sale once refunded" in html

    done = _refund_page(
        client,
        order,
        run="yes",
        scope="pieces",
        items=[str(first.pk)],
        relist=[str(first.pk)],
        reason="not_as_described",
        note="Scratch on the clasp",
    )

    assert done.status_code == 302
    made = OrderRefund.objects.get()
    assert made.created_by == finance and made.note == "Scratch on the clasp"
    assert list(made.items.all()) == [first]
    assert Listing.objects.filter(piece=first.piece, status=ListingStatus.LIVE).exists()


def test_a_refused_refund_keeps_what_was_typed(client: Client, finance: Any) -> None:
    order = paid()
    admin_login(client, finance)

    page = _refund_page(client, order, run="yes", scope="amount", amount="99999", reason="goodwill")

    html = page.content.decode()
    assert "no more than $12,500.00" in html
    assert 'value="99999"' in html
    assert not OrderRefund.objects.exists()


def test_the_amount_box_reads_dollars(client: Client, finance: Any) -> None:
    order = paid()
    admin_login(client, finance)

    _refund_page(client, order, run="yes", scope="amount", amount="$1,250.50", reason="goodwill")

    assert OrderRefund.objects.get().amount_minor == 125_050


def test_support_staff_cannot_refund(client: Client) -> None:
    order = paid()
    support = make_staff("help@samwab.com", roles.SUPPORT)
    admin_login(client, support)

    listing = client.get("/admin/orders/order/").content.decode()
    _refund_page(client, order, run="yes", reason="goodwill")

    assert "Refund…" not in listing
    assert not OrderRefund.objects.exists()


def test_the_order_page_lists_its_refunds(client: Client, finance: Any) -> None:
    order = paid()
    fake_provider().refund_status_next = "pending"
    refund(order, finance, scope="amount", amount_minor=8_000, reason="goodwill", note="Late")
    admin_login(client, finance)

    html = client.get(f"/admin/orders/order/{order.pk}/change/").content.decode()

    assert "Pending at Stripe" in html and "$80.00" in html and "Late" in html


def test_a_mail_outage_holds_the_email_for_the_jobs(
    finance: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = paid()

    def down(message: Any) -> None:
        raise OSError("mail is down")

    monkeypatch.setattr("apps.shop.orders.emails.deliver", down)
    made = refund(order, finance)
    made.refresh_from_db()
    assert made.notice_sent_at is None and mail.outbox == []
    order.refresh_from_db()
    assert order.status == OrderStatus.REFUNDED  # the refund stands

    monkeypatch.undo()
    with TestCase.captureOnCommitCallbacks(execute=True):
        report = {row["job"]: row for row in jobs.run_all(30)}

    assert report["send_waiting_refund_emails"]["counts"] == {"sent": 1, "left": 0}
    assert len(mail.outbox) == 1


def test_a_bag_that_failed_authentication_has_its_own_reason(client: Client, finance: Any) -> None:
    """Build E53 (the ML team): the buyer sees why, and we can count them."""
    order = paid()
    refund(order, finance, reason="failed_authentication")
    client.force_login(order.buyer)

    [shown] = client.get(f"/api/v1/orders/{order.pk}/").json()["refunds"]

    assert (shown["reason"], shown["reason_label"]) == (
        "failed_authentication",
        "It failed authentication",
    )
