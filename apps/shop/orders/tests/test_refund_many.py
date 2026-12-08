"""Build E37 (decision D101): "Refund whole orders and put back on sale…" in the
admin, for the test orders bought with the sandbox card.

Staff with the refund permission choose the orders; a page lists each one, its
pieces and the amount; on confirm, each order is refunded whole through
``refunds.refund_order`` (reason "other", one note for all), with every piece still
in the vault put back on sale once Stripe confirms. An order that cannot be
refunded is named and skipped; the others still go ahead.
"""

from datetime import timedelta
from typing import Any

import pytest
from django.contrib.messages import get_messages
from django.core import mail
from django.test import Client
from django.utils import timezone

from apps.money.payments.providers import fake_provider
from apps.shop.listings.enums import ListingStatus
from apps.shop.listings.models import Listing
from apps.shop.orders import courier, refunds
from apps.shop.orders.enums import OrderStatus, RefundReason, RefundScope
from apps.shop.orders.models import Order, OrderRefund
from apps.shop.orders.tests.helpers import buyer, live_listing, place_order, stripe_says
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db

LIST = "/admin/orders/order/"
ACTION = "refund_many"


@pytest.fixture(autouse=True)
def _site(settings: Any) -> None:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    settings.MY_VAULT_URL = "https://samwabluxury.com/my-vault"


@pytest.fixture
def finance() -> Any:
    return make_staff("fin@samwab.com", roles.FINANCE)


@pytest.fixture
def finance_client(client: Client, finance: Any) -> Client:
    admin_login(client, finance)
    return client


def paid(email: str = "ada@example.com", bag: int = 1) -> Order:
    order, _ = place_order(buyer(email), bag=[live_listing() for _ in range(bag)])
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    assert order.status == OrderStatus.PAID
    mail.outbox.clear()
    return order


def post(client: Client, orders: list[Order], **typed: Any) -> Any:
    body = {"action": ACTION, "_selected_action": [str(order.pk) for order in orders], **typed}
    return client.post(LIST, body)


def confirm(client: Client, orders: list[Order], **typed: Any) -> Any:
    typed.setdefault("note", "Test order")
    typed.setdefault("sure", "yes")
    return post(client, orders, run="yes", **typed)


def said(response: Any) -> list[str]:
    return [str(message) for message in get_messages(response.wsgi_request)]


def live_copies(order: Order) -> int:
    pieces = [item.piece for item in order.items.all()]
    return Listing.objects.filter(piece__in=pieces, status=ListingStatus.LIVE).count()


# ---------- the confirmation page ----------


def test_the_page_lists_each_order_its_pieces_and_the_amount(finance_client: Client) -> None:
    first, second = paid("ada@example.com", bag=2), paid("bisi@example.com")

    response = post(finance_client, [first, second])

    html = response.content.decode()
    assert response.status_code == 200
    assert "Refund whole orders and put back on sale" in html
    for order in (first, second):
        assert f"Order {order.order_number}" in html
        for item in order.items.all():
            assert item.piece.title in html
    assert "back on sale once Stripe confirms" in html
    assert "$12,500.00" in html and "$25,000.00" in html
    assert "2 orders, $37,500.00 in all" in html
    assert 'value="Test order"' in html
    assert "Refund 2 orders" in html
    assert not OrderRefund.objects.exists()  # the page alone refunds nothing


def test_an_order_that_cannot_be_refunded_is_shown_as_skipped(finance_client: Client) -> None:
    good = paid()
    waiting, _ = place_order(buyer("cy@example.com"))  # never paid

    html = post(finance_client, [good, waiting]).content.decode()

    assert "Skipped:" in html
    assert "1 order, $12,500.00 in all" in html


def test_nothing_refundable_offers_no_button(finance_client: Client) -> None:
    waiting, _ = place_order(buyer())

    html = post(finance_client, [waiting]).content.decode()

    assert "Nothing to refund" in html
    assert 'name="sure"' not in html


def test_a_piece_that_left_the_vault_is_shown_staying_off(finance_client: Client) -> None:
    order = paid()
    courier.book(
        order,
        by=order.buyer,
        carrier="DHL",
        tracking_number="JD1",
        collection_at=timezone.now() + timedelta(days=1),
        agent_name="Tunde",
    )
    courier.hand_over(order, by=make_staff("in@samwab.com"), agent_name="Tunde", seal_number="S1")

    html = post(finance_client, [order]).content.decode()

    assert "stays off the shop (it has left the vault)" in html


# ---------- confirming ----------


def test_confirming_refunds_each_order_whole_and_relists_its_pieces(
    finance_client: Client, finance: Any
) -> None:
    first, second = paid("ada@example.com", bag=2), paid("bisi@example.com")

    response = confirm(finance_client, [first, second])

    assert response.status_code == 302
    for order in (first, second):
        order.refresh_from_db()
        made = OrderRefund.objects.get(order=order)
        assert order.status == OrderStatus.REFUNDED
        assert made.scope == RefundScope.WHOLE and made.amount_minor == order.total_minor
        assert made.reason == RefundReason.OTHER and made.note == "Test order"
        assert made.created_by == finance
        assert live_copies(order) == order.items.count()
    words = said(response)
    assert any(
        f"Refunded 2 orders: {first.order_number} ($25,000.00), "
        f"{second.order_number} ($12,500.00)" in line
        for line in words
    )


def test_the_note_is_typed_once_for_all(finance_client: Client) -> None:
    first, second = paid("ada@example.com"), paid("bisi@example.com")

    confirm(finance_client, [first, second], note="  Sandbox card, 6 Dec  ")

    assert {made.note for made in OrderRefund.objects.all()} == {"Sandbox card, 6 Dec"}


def test_one_refused_order_does_not_stop_the_others(finance_client: Client) -> None:
    done_before, fresh = paid("ada@example.com"), paid("bisi@example.com")
    refunds.refund_whole_and_relist(done_before, by=make_staff("f2@samwab.com"), note="Earlier")

    response = confirm(finance_client, [done_before, fresh])

    fresh.refresh_from_db()
    assert fresh.status == OrderStatus.REFUNDED
    assert OrderRefund.objects.filter(order=done_before).count() == 1
    words = said(response)
    assert any(line.startswith(f"{done_before.order_number} was not refunded:") for line in words)
    assert any(f"Refunded 1 order: {fresh.order_number}" in line for line in words)


def test_stripe_unreachable_for_one_order_is_named(finance_client: Client) -> None:
    first, second = paid("ada@example.com"), paid("bisi@example.com")
    fake_provider().fail_next = True  # the first call to Stripe fails

    response = confirm(finance_client, [first, second])

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.status == OrderStatus.PAID and not OrderRefund.objects.filter(order=first)
    assert second.status == OrderStatus.REFUNDED
    assert any(
        line.startswith(f"{first.order_number} was not refunded:") for line in said(response)
    )


def test_a_piece_that_left_the_vault_is_refunded_but_not_relisted(finance_client: Client) -> None:
    order = paid()
    courier.book(
        order,
        by=order.buyer,
        carrier="DHL",
        tracking_number="JD1",
        collection_at=timezone.now() + timedelta(days=1),
        agent_name="Tunde",
    )
    courier.hand_over(order, by=make_staff("in@samwab.com"), agent_name="Tunde", seal_number="S1")

    confirm(finance_client, [order])

    order.refresh_from_db()
    assert order.status == OrderStatus.REFUNDED
    assert live_copies(order) == 0


def test_pieces_wait_for_stripe_when_it_says_pending(finance_client: Client) -> None:
    order = paid()
    fake_provider().refund_status_next = "pending"

    confirm(finance_client, [order])

    order.refresh_from_db()
    assert OrderRefund.objects.get(order=order).money_back.status == "pending"
    assert order.status == OrderStatus.PAID
    assert live_copies(order) == 0


def test_the_box_must_be_ticked(finance_client: Client) -> None:
    order = paid()

    response = post(finance_client, [order], run="yes", note="Test order")

    assert response.status_code == 200
    assert "Tick the box to confirm" in response.content.decode()
    assert not OrderRefund.objects.exists()


def test_a_note_is_needed(finance_client: Client) -> None:
    order = paid()

    response = confirm(finance_client, [order], note="   ")

    assert "Type a note for staff" in response.content.decode()
    assert not OrderRefund.objects.exists()


def test_at_most_25_orders_at_once(finance_client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(refunds, "AT_ONCE", 1)
    first, second = paid("ada@example.com"), paid("bisi@example.com")

    response = confirm(finance_client, [first, second])

    assert any("Choose at most 1 orders" in line for line in said(response))
    assert not OrderRefund.objects.exists()
    assert refunds.AT_ONCE == 1  # the real limit, 25, is restored after the test


def test_the_real_limit_is_25() -> None:
    assert refunds.AT_ONCE == 25


# ---------- who may ----------


def test_support_staff_do_not_see_it_and_cannot_post_it(client: Client) -> None:
    order = paid()
    admin_login(client, make_staff("help@samwab.com", roles.SUPPORT))

    listing = client.get(LIST).content.decode()
    confirm(client, [order])

    assert "Refund whole orders and put back on sale" not in listing
    assert not OrderRefund.objects.exists()


def test_finance_staff_see_it_in_the_actions(finance_client: Client) -> None:
    paid()

    html = finance_client.get(LIST).content.decode()

    assert "Refund whole orders and put back on sale…" in html


def test_a_signed_out_post_refunds_nothing(client: Client) -> None:
    order = paid()

    response = confirm(client, [order])

    assert response.status_code == 302 and "/admin/login/" in response["Location"]
    assert not OrderRefund.objects.exists()


def test_confirming_twice_refunds_once(finance_client: Client) -> None:
    order = paid()

    confirm(finance_client, [order])
    second = confirm(finance_client, [order])

    assert OrderRefund.objects.filter(order=order).count() == 1
    assert any(line.startswith(f"{order.order_number} was not refunded:") for line in said(second))
