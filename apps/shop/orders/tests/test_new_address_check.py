"""E60: an order to a never-used address needs her password or two-step code again."""

import time
from typing import Any

import pytest
from django.test import Client

from apps.shop.orders.enums import OrderStatus
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import address_of, buyer, live_listing, place_order, post_order
from apps.users.accounts.models import User
from apps.users.addresses.models import Address
from apps.users.addresses.tests.helpers import make_address

pytestmark = pytest.mark.django_db

ALLAUTH = "/_allauth/browser/v1"
PASSWORD = "correct-horse-battery-9"  # noqa: S105 (the test helper's)


@pytest.fixture(autouse=True)
def _check_on(settings: Any) -> None:
    settings.NEW_ADDRESS_NEEDS_PROOF = True


@pytest.fixture
def ada(client: Client) -> User:
    user = buyer()
    client.force_login(user)  # signed in, but nothing proved in this session
    return user


def order_body(address: Address, **fields: Any) -> dict[str, Any]:
    return {
        "listing_ids": [str(live_listing().pk)],
        "payment_option": "pay_in_full",
        "delivery_choice": "buyer_courier",
        "shipping_address_id": str(address.pk),
        **fields,
    }


def test_a_new_address_asks_her_to_confirm_its_her(client: Client, ada: User) -> None:
    response = post_order(client, order_body(address_of(ada)))

    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "reauthentication_required"
    assert body["detail"].startswith("For your safety, confirm it's you")
    assert [error["field"] for error in body["errors"]] == ["password"]
    assert not Order.objects.exists()


def test_after_her_password_the_order_goes_through(client: Client, ada: User) -> None:
    address = address_of(ada)
    assert post_order(client, order_body(address), key="k1").status_code == 403

    proved = client.post(
        f"{ALLAUTH}/auth/reauthenticate", {"password": PASSWORD}, content_type="application/json"
    )
    assert proved.status_code == 200, proved.content

    again = post_order(client, order_body(address), key="k2")  # a new key: k1 keeps its 403
    assert again.status_code == 201, again.content


def test_a_wrong_password_proves_nothing(client: Client, ada: User) -> None:
    client.post(
        f"{ALLAUTH}/auth/reauthenticate", {"password": "wrong-one"}, content_type="application/json"
    )
    assert post_order(client, order_body(address_of(ada))).status_code == 403


def test_the_proof_lasts_ten_minutes(client: Client, ada: User, monkeypatch: Any) -> None:
    client.post(
        f"{ALLAUTH}/auth/reauthenticate", {"password": PASSWORD}, content_type="application/json"
    )
    later = time.time() + 601
    monkeypatch.setattr("apps.shop.orders.new_address_check.time.time", lambda: later)
    assert post_order(client, order_body(address_of(ada))).status_code == 403


def test_an_address_she_has_had_an_order_delivered_to_needs_nothing(
    client: Client, ada: User
) -> None:
    home = address_of(ada)
    earlier, _ = place_order(ada, shipping_address=home)
    Order.objects.filter(pk=earlier.pk).update(status=OrderStatus.PAID)
    # The same place typed a little differently, as a new address-book entry.
    again = make_address(ada, line1=home.line1.upper() + ".", postal_code=home.postal_code)

    assert post_order(client, order_body(again)).status_code == 201


def test_an_unpaid_earlier_order_does_not_count(client: Client, ada: User) -> None:
    home = address_of(ada)
    place_order(ada, shipping_address=home)  # still waiting for payment
    assert post_order(client, order_body(home), key="k2").status_code == 403


def test_collecting_at_the_vault_needs_nothing(client: Client, ada: User, settings: Any) -> None:
    settings.DELIVERY_CHOICES_OFFERED = ["buyer_courier", "collect_in_person"]
    body = order_body(address_of(ada), delivery_choice="collect_in_person")
    assert post_order(client, body).status_code == 201


def test_two_step_is_offered_when_she_has_it(client: Client, ada: User) -> None:
    from allauth.mfa.models import Authenticator

    Authenticator.objects.create(user=ada, type=Authenticator.Type.TOTP, data={"secret": "x"})
    response = post_order(client, order_body(address_of(ada)))
    assert [error["field"] for error in response.json()["errors"]] == ["password", "mfa"]


def test_without_any_way_to_prove_it_she_is_never_stuck(client: Client, ada: User) -> None:
    ada.set_unusable_password()
    ada.save()
    client.force_login(ada)  # a new password signs her sessions out
    assert post_order(client, order_body(address_of(ada))).status_code == 201


def test_switched_off(client: Client, ada: User, settings: Any) -> None:
    settings.NEW_ADDRESS_NEEDS_PROOF = False
    assert post_order(client, order_body(address_of(ada))).status_code == 201


def test_migrate_waits_at_most_the_lock_timeout(monkeypatch: Any, settings: Any) -> None:
    """E60: on PostgreSQL, ``migrate`` sets ``lock_timeout`` first."""
    from django.core.management.commands.migrate import Command as DjangoMigrate

    from apps.platform.core.management.commands import migrate

    ran: list[Any] = []

    class FakeCursor:
        def __enter__(self) -> "FakeCursor":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def execute(self, sql: str, params: list[Any]) -> None:
            ran.append((sql, params))

    class FakeConnection:
        vendor = "postgresql"

        def cursor(self) -> FakeCursor:
            return FakeCursor()

    monkeypatch.setattr(migrate, "connections", {"default": FakeConnection()})
    monkeypatch.setattr(DjangoMigrate, "handle", lambda self, *a, **k: ran.append("migrated"))
    settings.MIGRATE_LOCK_TIMEOUT = "10s"

    migrate.Command().handle(database="default")

    assert ran == [("SELECT set_config('lock_timeout', %s, false)", ["10s"]), "migrated"]
