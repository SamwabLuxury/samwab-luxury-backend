"""Offers on seller listings (build E44; the ML engineer's Part B, chosen in D128)."""

from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.test import Client
from django.utils import timezone

from apps.platform.audit.models import AuditEvent
from apps.shop.listings import services as listings
from apps.shop.listings.models import Listing
from apps.shop.listings.tests.helpers import make_live_listing, ready_piece
from apps.shop.offers import services
from apps.shop.offers.models import ListingReservation, Message, Offer
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db

ASK, FLOOR = 800_000, 600_000
SECRET = ("600000", "6,000.00", "floor", "lowest", "auto_accept", "auto_declined")


@pytest.fixture
def seller() -> Any:
    return make_user("seller@example.com")


@pytest.fixture
def listing(seller: Any) -> Listing:
    piece = ready_piece(source="consigned", current_owner=seller, title="Classic Flap, Black")
    found = Listing(piece=piece, fulfilment="from_vault", ask_minor=ASK, floor_minor=FLOOR)
    found.listed_by_owner = True  # type: ignore[attr-defined]
    listings.create_listing(found, by=seller)
    return listings.publish_listing(found, by=seller)


def as_user(client: Client, email: str) -> Any:
    user = make_user(email)
    client.force_login(user)
    return user


def offer(client: Client, listing: Listing, amount: int, key: str = "k1") -> Any:
    return client.post(
        f"/api/v1/listings/{listing.pk}/offers/",
        {"amount_minor": amount},
        content_type="application/json",
        headers={"Idempotency-Key": key},
    )


def act(client: Client, offer_id: Any, action: str, amount: int | None = None) -> Any:
    body = {"amount_minor": amount} if amount is not None else {}
    return client.post(
        f"/api/v1/offers/{offer_id}/{action}/", body, content_type="application/json"
    )


def thread(client: Client, conversation_id: Any) -> Any:
    return client.get(f"/api/v1/conversations/{conversation_id}/messages/")


def no_secrets(*responses: Any) -> None:
    for response in responses:
        text = response.content.decode() if hasattr(response, "content") else str(response)
        for secret in SECRET:
            assert secret not in text, secret


def test_house_stock_takes_no_offers(client: Client) -> None:
    house = make_live_listing()
    as_user(client, "buyer@example.com")
    response = offer(client, house, 700_000)
    assert response.status_code == 409
    assert response.json()["code"] == "offers_not_open"
    page = client.get(f"/api/v1/listings/{house.pk}/").json()
    assert page["offers"] == {"accepted": False, "minimum": None, "reserved": False}


def test_the_listing_page_shows_the_rule_not_the_lowest_price(
    client: Client, listing: Listing
) -> None:
    page = client.get(f"/api/v1/listings/{listing.pk}/")
    body = page.json()["offers"]
    assert body["accepted"] is True and body["reserved"] is False
    assert body["minimum"]["amount"] == 400_000
    no_secrets(page)


def test_offer_counter_accept_pay(client: Client, listing: Listing, seller: Any) -> None:
    from apps.shop.orders.tests.helpers import place_order, stripe_says

    buyer = as_user(client, "buyer@example.com")
    seen = []
    made = offer(client, listing, 700_000)
    assert made.status_code == 201, made.content
    seen.append(made)
    conversation = made.json()
    assert conversation["role"] == "buyer"
    first = conversation["latest_offer"]
    assert (first["status"], first["amount"]["amount"], first["can_withdraw"]) == (
        "open",
        700_000,
        True,
    )
    assert first["you_receive"] is None
    assert [m["body"] for m in conversation["messages"]] == ["Offer: $7,000.00"]

    # Another buyer's offer, still open when the piece sells.
    other = Client()
    other.force_login(make_user("other@example.com"))
    assert offer(other, listing, 650_000, key="o1").status_code == 201

    client.force_login(seller)
    mine = thread(client, conversation["id"]).json()
    assert mine["role"] == "seller"
    assert mine["latest_offer"]["you_receive"]["amount"] == 525_000  # 25% fee
    assert mine["latest_offer"]["can_accept"] is True
    countered = act(client, first["id"], "counter", 760_000)
    assert countered.status_code == 200, countered.content
    counter_offer = countered.json()["latest_offer"]

    client.force_login(buyer)
    view = thread(client, conversation["id"])
    seen.append(view)
    assert view.json()["latest_offer"]["can_accept"] is True
    accepted = act(client, counter_offer["id"], "accept")
    assert accepted.status_code == 200, accepted.content
    seen.append(accepted)
    reservation = accepted.json()["reservation"]
    assert reservation["for_me"] is True and reservation["amount"]["amount"] == 760_000

    page = client.get(f"/api/v1/listings/{listing.pk}/")
    assert page.json()["offers"]["reserved"] is True
    seen.append(page)

    blocked = offer(other, listing, 700_000, key="o2")
    assert blocked.status_code == 409
    from apps.shop.offers.exceptions import ListingReservedError

    with pytest.raises(ListingReservedError):
        place_order(make_user("other@example.com"), listing)

    order, _ = place_order(buyer, listing)
    item = order.items.get()
    assert (item.price_minor, item.seller_share_minor, item.kind) == (
        760_000,
        570_000,
        "consignment_sale",
    )
    stripe_says(order, "succeeded")
    assert ListingReservation.objects.get().status == "paid"
    assert Offer.objects.get(amount_minor=650_000).status == "expired"
    no_secrets(*seen)


def test_below_the_lowest_price_reads_like_a_decline(
    client: Client, listing: Listing, seller: Any
) -> None:
    as_user(client, "buyer@example.com")
    made = offer(client, listing, 500_000)
    assert made.status_code == 201
    body = made.json()
    assert body["latest_offer"]["status"] == "declined"
    assert [m["body"] for m in body["messages"]] == [
        "Offer: $5,000.00",
        "The seller didn't accept this offer.",
    ]
    no_secrets(made, thread(client, body["id"]))
    assert Offer.objects.get().status == "auto_declined"
    client.force_login(seller)
    assert thread(client, body["id"]).json()["latest_offer"]["status"] == "auto_declined"


@pytest.mark.parametrize(
    ("amount", "status", "code"),
    [(399_999, 422, "offer_too_low"), (800_000, 422, "offer_above_ask"), (50, 400, None)],
)
def test_amount_rules(
    client: Client, listing: Listing, amount: int, status: int, code: str | None
) -> None:
    as_user(client, "buyer@example.com")
    response = offer(client, listing, amount)
    assert response.status_code == status
    if code:
        assert response.json()["code"] == code


def test_one_open_offer_and_three_a_day(client: Client, listing: Listing) -> None:
    as_user(client, "buyer@example.com")
    first = offer(client, listing, 700_000, key="a").json()["latest_offer"]["id"]
    again = offer(client, listing, 710_000, key="b")
    assert again.status_code == 409 and again.json()["code"] == "offer_already_open"
    assert act(client, first, "withdraw").status_code == 200
    second = offer(client, listing, 710_000, key="c").json()["latest_offer"]["id"]
    act(client, second, "withdraw")
    third = offer(client, listing, 720_000, key="d").json()["latest_offer"]["id"]
    act(client, third, "withdraw")
    fourth = offer(client, listing, 730_000, key="e")
    assert fourth.status_code == 409 and fourth.json()["code"] == "too_many_offers"


def test_turns_and_strangers(client: Client, listing: Listing, seller: Any) -> None:
    as_user(client, "buyer@example.com")
    made = offer(client, listing, 700_000).json()
    offer_id = made["latest_offer"]["id"]
    mine = act(client, offer_id, "accept")
    assert mine.status_code == 409 and mine.json()["code"] == "not_your_turn"

    as_user(client, "stranger@example.com")
    assert act(client, offer_id, "accept").status_code == 404
    assert thread(client, made["id"]).status_code == 404

    client.force_login(seller)
    low = act(client, offer_id, "counter", 590_000)
    assert low.status_code == 422 and low.json()["code"] == "counter_below_lowest_price"
    assert act(client, offer_id, "withdraw").status_code == 409
    assert act(client, offer_id, "decline").status_code == 200
    again = act(client, offer_id, "accept")
    assert again.status_code == 409 and again.json()["code"] == "offer_closed"


def test_auto_accept_at_the_lowest_price(client: Client, listing: Listing, seller: Any) -> None:
    client.force_login(seller)
    settings = client.put(
        f"/api/v1/listings/{listing.pk}/offer-settings/",
        {"floor_minor": FLOOR, "auto_accept_at_lowest": True},
        content_type="application/json",
    )
    assert settings.status_code == 200
    as_user(client, "buyer@example.com")
    made = offer(client, listing, 650_000)
    assert made.json()["latest_offer"]["status"] == "accepted"
    assert made.json()["reservation"]["for_me"] is True
    no_secrets(made)


def test_offer_settings_are_the_sellers(client: Client, listing: Listing, seller: Any) -> None:
    url = f"/api/v1/listings/{listing.pk}/offer-settings/"
    as_user(client, "buyer@example.com")
    body = {"floor_minor": 1, "auto_accept_at_lowest": False}
    assert client.put(url, body, content_type="application/json").status_code in (400, 404)
    client.force_login(seller)
    high = client.put(
        url,
        {"floor_minor": 900_000, "auto_accept_at_lowest": True},
        content_type="application/json",
    )
    assert high.status_code == 422 and high.json()["code"] == "lowest_above_ask"
    none = client.put(
        url, {"floor_minor": None, "auto_accept_at_lowest": True}, content_type="application/json"
    )
    assert none.json() == {"floor_minor": None, "auto_accept_at_lowest": False}


def test_expiry_and_lapse_jobs(client: Client, listing: Listing, seller: Any) -> None:
    import time

    buyer = as_user(client, "buyer@example.com")
    first = offer(client, listing, 700_000, key="a").json()
    Offer.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    assert services.expire_offers(time.monotonic() + 30) == {"expired": 1, "left": 0}
    assert Offer.objects.get().status == "expired"
    assert thread(client, first["id"]).json()["messages"][-1]["body"] == (
        "This offer expired after 24 hours."
    )

    second = offer(client, listing, 700_000, key="b").json()["latest_offer"]["id"]
    client.force_login(seller)
    act(client, second, "accept")
    ListingReservation.objects.update(pay_by=timezone.now() - timedelta(minutes=1))
    assert services.lapse_unpaid_reservations(time.monotonic() + 30) == {"lapsed": 1, "left": 0}
    assert ListingReservation.objects.get().status == "lapsed"
    client.force_login(buyer)
    assert client.get(f"/api/v1/listings/{listing.pk}/").json()["offers"]["reserved"] is False
    assert offer(client, listing, 710_000, key="c").status_code == 201


def test_chat_blocks_contact_sharing(client: Client, listing: Listing, seller: Any) -> None:
    buyer = as_user(client, "buyer@example.com")
    conversation = offer(client, listing, 700_000).json()["id"]
    url = f"/api/v1/conversations/{conversation}/messages/"

    fine = client.post(url, {"body": "Does it come with the box?"}, content_type="application/json")
    assert fine.status_code == 201 and fine.json()["blocked"] is False
    bad = client.post(
        url, {"body": "WhatsApp me on +1 312 555 0199"}, content_type="application/json"
    )
    assert bad.status_code == 201
    assert (
        bad.json()["blocked"] is True
        and "keep contact and payment on Samwab" in bad.json()["warning"]
    )
    assert [m["body"] for m in thread(client, conversation).json()["messages"]][-1].startswith(
        "WhatsApp"
    )

    client.force_login(seller)
    bodies = [m["body"] for m in thread(client, conversation).json()["messages"]]
    assert "Does it come with the box?" in bodies
    assert not any("WhatsApp" in body for body in bodies)

    client.force_login(buyer)
    for text in ("my email ada@gmail.com", "pay by zelle"):
        client.post(url, {"body": text}, content_type="application/json")
    assert Message.objects.filter(moderation_status="blocked").count() == 3
    assert AuditEvent.objects.filter(action__endswith="chat_flagged").exists()


def test_conversations_list(client: Client, listing: Listing, seller: Any) -> None:
    as_user(client, "buyer@example.com")
    offer(client, listing, 700_000)
    mine = client.get("/api/v1/conversations/").json()
    assert [(c["role"], c["listing"]["title"]) for c in mine] == [("buyer", "Classic Flap, Black")]
    client.force_login(seller)
    assert [c["role"] for c in client.get("/api/v1/conversations/").json()] == ["seller"]


def test_the_list_takes_the_same_queries_however_long(
    client: Client, listing: Listing, seller: Any
) -> None:
    """Build E69: one query each for offers, reservations and photos, not per conversation."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from apps.shop.listings.tests.helpers import ready_piece

    def other_listing(n: int) -> Listing:
        piece = ready_piece(source="consigned", current_owner=seller, title=f"Bag {n}")
        found = Listing(piece=piece, fulfilment="from_vault", ask_minor=ASK, floor_minor=FLOOR)
        found.listed_by_owner = True  # type: ignore[attr-defined]
        listings.create_listing(found, by=seller)
        return listings.publish_listing(found, by=seller)

    as_user(client, "buyer@example.com")
    offer(client, listing, 700_000)

    def count() -> int:
        with CaptureQueriesContext(connection) as queries:
            assert client.get("/api/v1/conversations/").status_code == 200
        return len(queries)

    one = count()
    for n in range(3):
        offer(client, other_listing(n), 700_000, key=f"k{n + 2}")
    assert len(client.get("/api/v1/conversations/").json()) == 4
    assert count() == one


def test_conversations_about_one_listing(client: Client, listing: Listing, seller: Any) -> None:
    """Build E67: the piece page asks for hers on that listing only."""
    as_user(client, "buyer@example.com")
    offer(client, listing, 700_000)
    url = "/api/v1/conversations/"

    [mine] = client.get(url, {"listing": str(listing.pk)}).json()
    assert mine["role"] == "buyer"
    assert mine["latest_offer"]["amount"]["amount"] == 700_000
    assert client.get(url, {"listing": "01a28970-96d0-70a9-89b8-3469b9ccf4ea"}).json() == []
    assert client.get(url, {"listing": "not-a-uuid"}).json() == []


def test_offer_emails(
    client: Client, listing: Listing, seller: Any, django_capture_on_commit_callbacks: Any
) -> None:
    as_user(client, "buyer@example.com")
    with django_capture_on_commit_callbacks(execute=True):
        made = offer(client, listing, 700_000).json()
    [to_seller] = mail.outbox
    assert to_seller.to == ["seller@example.com"]
    assert to_seller.subject == "New offer on your Classic Flap, Black: $7,000.00"
    assert "You'd receive $5,250.00" in to_seller.body
    mail.outbox.clear()
    client.force_login(seller)
    with django_capture_on_commit_callbacks(execute=True):
        act(client, made["latest_offer"]["id"], "accept")
    subjects = sorted(message.subject for message in mail.outbox)
    assert subjects == [
        "Offer accepted on your Classic Flap, Black",
        "Offer accepted: pay $7,000.00 within 24 hours",
    ]
    buyer_mail = next(m for m in mail.outbox if m.to == ["buyer@example.com"])
    no_secrets(buyer_mail.body, buyer_mail.alternatives[0].content)  # type: ignore[attr-defined]
