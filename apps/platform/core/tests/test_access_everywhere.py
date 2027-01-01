"""Build E80: nobody can read or change another person's things, on any API route.

Ada owns one of everything private: an address, an order, a sale of her own bag, a bag
she is selling, a listing with offers, and a conversation with a buyer. Eve signs in and
calls every signed-in route that takes an id, with every method it answers, using Ada's
ids. Each call must be refused (403 or 404) and nothing of Ada's may change.

The route list is read from the URL configuration, so a new private route fails
``test_every_private_route_is_checked`` until it is added to ``OWNED`` (Eve must be refused)
or ``SHARED`` (with the reason anyone signed in may use it).
"""

from collections.abc import Iterator
from typing import Any

import pytest
from django.forms.models import model_to_dict
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.permissions import AllowAny

from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import draft
from apps.shop.listings import services as listings
from apps.shop.listings.models import Listing
from apps.shop.listings.tests.helpers import ready_piece
from apps.shop.offers.models import Offer
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import place_order
from apps.shop.orders.tests.test_seller_shipping import bought, sellers_bag
from apps.users.addresses.models import Address
from apps.users.addresses.tests.helpers import make_address, make_user

pytestmark = pytest.mark.django_db

# Routes whose id names something of Ada's: Eve must always be refused.
OWNED = {
    "api/v1/me/addresses/<uuid:pk>/": "address",
    "api/v1/orders/<uuid:id>/": "order",
    "api/v1/orders/<uuid:id>/cancel/": "order",
    "api/v1/orders/<uuid:id>/courier/": "order",
    "api/v1/orders/<uuid:id>/collection/": "order",
    "api/v1/orders/<uuid:id>/confirm-delivery/": "order",
    "api/v1/orders/<uuid:id>/returns/": "order",
    "api/v1/sell/sales/<uuid:id>/": "sale",
    "api/v1/sell/sales/<uuid:id>/sent/": "sale",
    "api/v1/sell/submissions/<str:id>/": "submission",
    "api/v1/sell/submissions/<str:id>/shots/": "submission",
    "api/v1/sell/submissions/<str:id>/photos/": "submission",
    "api/v1/sell/submissions/<str:id>/check/": "submission",
    "api/v1/sell/submissions/<str:id>/authentication/": "submission",
    "api/v1/sell/submissions/<str:id>/authenticate-now/": "submission",
    "api/v1/sell/submissions/<str:id>/camera/": "submission",
    "api/v1/sell/submissions/<str:id>/camera/reconnect/": "submission",
    "api/v1/sell/submissions/<str:id>/camera/end/": "submission",
    "api/v1/sell/submissions/<str:id>/status/": "submission",
    "api/v1/sell/submissions/<str:id>/identification/": "submission",
    "api/v1/sell/submissions/<str:id>/payout-preview/": "submission",
    "api/v1/sell/submissions/<str:id>/list/": "submission",
    "api/v1/listings/<str:id>/offer-settings/": "listing",
    "api/v1/conversations/<str:id>/messages/": "conversation",
    "api/v1/offers/<str:id>/accept/": "offer",
    "api/v1/offers/<str:id>/counter/": "offer",
    "api/v1/offers/<str:id>/decline/": "offer",
    "api/v1/offers/<str:id>/withdraw/": "offer",
}
# Signed-in routes whose id is not someone else's thing, and why.
SHARED = {
    "api/v1/me/saved/<uuid:listing_id>/": "saves a public listing to her own list",
    "api/v1/me/consents/<str:kind>/": "her own consent for a kind of document",
    "api/v1/listings/<str:id>/offers/": "anyone signed in may make an offer on a live listing",
}
METHODS = ("get", "post", "put", "patch", "delete")


def _walk() -> Iterator[tuple[str, Any]]:
    """Every API route and its view class."""

    def walk(patterns: list[Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
        for pattern in patterns:
            if isinstance(pattern, URLResolver):
                yield from walk(pattern.url_patterns, prefix + str(pattern.pattern))
            elif isinstance(pattern, URLPattern):
                yield prefix + str(pattern.pattern), pattern.callback

    for route, callback in walk(get_resolver().url_patterns):
        view = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
        if route.startswith("api/v1/") and view is not None:
            yield route, view


def _routes() -> Iterator[tuple[str, Any]]:
    """The API routes that take an id."""
    return ((route, view) for route, view in _walk() if "<" in route)


def _private(view: Any) -> bool:
    return not any(issubclass(p, AllowAny) for p in getattr(view, "permission_classes", []))


def test_every_private_route_is_checked() -> None:
    private = {route for route, view in _routes() if _private(view)}
    unlisted = private - OWNED.keys() - SHARED.keys()
    assert not unlisted, f"New private routes: add each to OWNED or SHARED: {sorted(unlisted)}"
    gone = (OWNED.keys() | SHARED.keys()) - private
    assert not gone, f"Routes no longer exist or are public now: {sorted(gone)}"


@pytest.fixture
def adas_things(client: Client, settings: Any) -> dict[str, Any]:
    settings.SELLER_HELD_SALES_OPEN = True
    settings.DELIVERY_CHOICES_OFFERED = [*settings.DELIVERY_CHOICES_OFFERED, "seller_ships"]
    ada = make_user("ada@example.com")
    carl = make_user("carl@example.com")
    order, _ = place_order(ada)
    sale = bought(sellers_bag(seller=ada), who=carl)
    piece = ready_piece(source="consigned", current_owner=ada, title="Classic Flap, Black")
    listing = Listing(piece=piece, fulfilment="from_vault", ask_minor=800_000, floor_minor=600_000)
    listing.listed_by_owner = True  # type: ignore[attr-defined]
    listings.create_listing(listing, by=ada)
    listing = listings.publish_listing(listing, by=ada)
    client.force_login(carl)
    made = client.post(
        f"/api/v1/listings/{listing.pk}/offers/",
        {"amount_minor": 700_000},
        content_type="application/json",
        headers={"Idempotency-Key": "carl-1"},
    )
    assert made.status_code == 201, made.content
    offer = Offer.objects.get(pk=made.json()["latest_offer"]["id"])
    client.logout()
    return {
        "address": make_address(ada),
        "order": order,
        "sale": sale,
        "submission": draft(ada),
        "listing": listing,
        "offer": offer,
        "conversation": offer.conversation,
    }


def _snapshot(things: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = {}
    for name, thing in things.items():
        thing.refresh_from_db()
        found[name] = model_to_dict(thing)
    return found


def test_eve_is_refused_on_every_route_with_adas_ids(
    client: Client, adas_things: dict[str, Any]
) -> None:
    before = _snapshot(adas_things)
    client.force_login(make_user("eve@example.com"))
    let_through = []
    for route, view in _routes():
        if route not in OWNED:
            continue
        thing = adas_things[OWNED[route]]
        url = "/" + route.split("<", 1)[0] + str(thing.pk) + route.split(">", 1)[1]
        for method in METHODS:
            if not hasattr(view, method) or method not in view.http_method_names:
                continue
            response = getattr(client, method)(
                url, {}, content_type="application/json", headers={"Idempotency-Key": "eve"}
            )
            if response.status_code not in (403, 404):
                let_through.append(f"{method.upper()} {url} -> {response.status_code}")
    assert not let_through, "Eve was not refused:\n" + "\n".join(let_through)
    assert _snapshot(adas_things) == before, "Something of Ada's changed"


def test_the_world_is_real(client: Client, adas_things: dict[str, Any]) -> None:
    """Ada herself can read each thing, so the refusals above mean something."""
    client.force_login(adas_things["order"].buyer)
    for path in (
        f"/api/v1/me/addresses/{adas_things['address'].pk}/",
        f"/api/v1/orders/{adas_things['order'].pk}/",
        f"/api/v1/sell/sales/{adas_things['sale'].pk}/",
        f"/api/v1/sell/submissions/{adas_things['submission'].pk}/",
        f"/api/v1/conversations/{adas_things['conversation'].pk}/messages/",
    ):
        assert client.get(path).status_code == 200, path
    assert Address.objects.count() >= 1 and SellSubmission.objects.count() == 1
    assert Order.objects.count() == 2


LISTS = (
    "/api/v1/me/addresses/",
    "/api/v1/orders/",
    "/api/v1/sell/submissions/",
    "/api/v1/sell/sales/",
    "/api/v1/sell/listings/",
    "/api/v1/sell/vault-pieces/",
    "/api/v1/conversations/",
    "/api/v1/me/pieces/",
)


def test_eves_lists_hold_nothing_of_adas(client: Client, adas_things: dict[str, Any]) -> None:
    ids = {str(thing.pk) for thing in adas_things.values()}
    client.force_login(make_user("eve@example.com"))
    for path in LISTS:
        response = client.get(path)
        assert response.status_code == 200, (path, response.status_code)
        leaked = [each for each in ids if each in response.content.decode()]
        assert not leaked, (path, leaked)
