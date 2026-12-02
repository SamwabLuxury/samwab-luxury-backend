"""Build E27's migrations: every order made before it (one piece each) becomes an
order with one item, and undoing the build puts them back as they were."""

from datetime import timedelta
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.shop.listings.tests.helpers import make_live_listing
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = [("orders", "0004_tax_calculation_id")]
AFTER = [("orders", "0007_order_items_only")]


def migrate(to: list[tuple[str, str]]) -> Any:
    executor = MigrationExecutor(connection)
    executor.migrate(to)
    executor.loader.build_graph()
    return executor.loader.project_state(to).apps


@pytest.fixture(autouse=True)
def back_to_the_newest_migrations() -> Any:
    """Leave the test database on every app's newest migration, not on ``AFTER``:
    tests that run later (transactional ones run last) need the newest columns.
    Found in build E29, whose ``orders.0008`` came after ``AFTER``."""
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def old_order(apps: Any, listing: Any, buyer: Any, **fields: Any) -> Any:
    order = apps.get_model("orders", "Order")
    item = listing.ask_minor
    return order.objects.create(
        order_number=fields.pop("order_number", "2611-0001"),
        kind="house_sale",
        listing_id=listing.pk,
        piece_id=listing.piece_id,
        buyer_id=buyer.pk,
        seller_id=listing.seller_id,
        channel="buy_now",
        item_minor=item,
        seller_share_minor=item,
        total_minor=item,
        delivery_choice="buyer_courier",
        hold_until=timezone.now() + timedelta(minutes=15),
        **fields,
    )


def test_old_orders_become_orders_with_one_item_and_back_again() -> None:
    listing, sold = make_live_listing(), make_live_listing()
    ada = make_user("ada@example.com")
    apps = migrate(BEFORE)
    waiting = old_order(apps, listing, ada, acquisition_source="referral")
    old_order(apps, sold, ada, order_number="2611-0002", status="cancelled")

    apps = migrate(AFTER)

    order = apps.get_model("orders", "Order").objects.get(pk=waiting.pk)
    item = apps.get_model("orders", "OrderItem").objects.get(order=order)
    assert (item.position, item.kind, item.listing_id, item.piece_id) == (
        1,
        "house_sale",
        listing.pk,
        listing.piece_id,
    )
    assert (item.price_minor, item.seller_share_minor) == (listing.ask_minor, listing.ask_minor)
    assert item.seller_id == listing.seller_id and item.holds_listing
    assert order.subtotal_minor == listing.ask_minor
    assert order.acquisition_source == "friend"  # "Referral" is "A friend" on the screen
    closed = apps.get_model("orders", "OrderItem").objects.get(order__order_number="2611-0002")
    assert not closed.holds_listing  # a cancelled order no longer holds its piece

    apps = migrate(BEFORE)

    back = apps.get_model("orders", "Order").objects.get(pk=waiting.pk)
    assert (back.listing_id, back.piece_id, back.seller_id) == (
        listing.pk,
        listing.piece_id,
        listing.seller_id,
    )
    assert back.item_minor == back.seller_share_minor == listing.ask_minor
    migrate(AFTER)


def test_an_order_with_two_pieces_cannot_be_undone() -> None:
    first, second = make_live_listing(), make_live_listing()
    ada = make_user("ada@example.com")
    apps = migrate(BEFORE)
    order = old_order(apps, first, ada)
    apps = migrate(AFTER)
    apps.get_model("orders", "OrderItem").objects.create(
        order_id=order.pk,
        position=2,
        kind="house_sale",
        listing_id=second.pk,
        piece_id=second.piece_id,
        seller_id=second.seller_id,
        price_minor=1,
        seller_share_minor=1,
    )

    with pytest.raises(RuntimeError, match="has 2 pieces"):
        migrate(BEFORE)
    migrate(AFTER)
