"""Build E65: her selling desk on real data (her listings, their offers, the counts)."""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.conftest import service
from apps.inventory.submissions.tests.helpers import FakeService
from apps.inventory.submissions.tests.test_going_live import accepted, list_it
from apps.shop.listings.enums import ListingStatus
from apps.shop.listings.models import Listing
from apps.shop.offers import services as offers
from apps.shop.offers.models import Offer
from apps.users.accounts.models import User

pytestmark = pytest.mark.django_db
__all__ = ["service"]  # the sell flow's fixture, used by name

LISTINGS = "/api/v1/sell/listings/"
DESK = "/api/v1/sell/desk/"


@pytest.fixture
def agreement() -> Any:
    from apps.users.legal.enums import DocumentKind
    from apps.users.legal.tests.helpers import publish

    return publish(DocumentKind.CONSIGNMENT_AGREEMENT, version="1.0")


def listed(client: Client, key: str = "list-1", **body: Any) -> Listing:
    submission = accepted(client)
    response = list_it(client, submission, key=key, **body)
    assert response.status_code == 200, response.content
    found = SellSubmission.objects.get(pk=submission.pk)
    assert found.piece_id is not None
    return Listing.objects.get(piece_id=found.piece_id)


def buyer(email: str = "buyer@example.com") -> User:
    return User.objects.create_user(email=email, password=None)


def test_her_desk_lists_her_bags_with_the_offers_waiting_for_her(
    client: Client, service: FakeService, agreement: Any
) -> None:
    listing = listed(client, ask_minor=490000, floor_minor=400000)
    offers.make_offer(listing, buyer(), 420000)
    offers.make_offer(listing, buyer("second@example.com"), 450000)
    seller = listing.seller
    assert seller is not None
    client.force_login(seller)

    response = client.get(LISTINGS)

    assert response.status_code == 200, response.content
    [mine] = response.json()["results"]
    assert mine["id"] == str(listing.pk)
    assert mine["status"] == "live"
    assert mine["ask"]["amount"] == 490000
    assert mine["floor"]["amount"] == 400000  # only she sees it
    assert mine["takes_offers"] is True
    assert mine["open_offers"] == 2
    assert mine["best_offer"]["amount"]["amount"] == 450000
    best = Offer.objects.get(amount_minor=450000)
    assert mine["best_offer"]["conversation_id"] == str(best.conversation_id)  # E66
    assert mine["verification_label"] == "authenticated_before_it_ships"
    assert mine["drop_number"] is None
    assert mine["submission_id"] is not None
    assert mine["piece"]["media"], "her photos, as buyers see them"

    assert client.get(DESK).json() == {"live": 1, "sold": 0, "open_offers": 2, "in_vault": 0}


def test_only_offers_waiting_for_her_count(
    client: Client, service: FakeService, agreement: Any
) -> None:
    listing = listed(client, ask_minor=490000, floor_minor=None)
    first = offers.make_offer(listing, buyer(), 420000)
    late = offers.make_offer(listing, buyer("late@example.com"), 430000)
    Offer.objects.filter(pk=late.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    seller = listing.seller
    assert seller is not None
    offers.decline(first, seller)
    client.force_login(seller)

    [mine] = client.get(LISTINGS).json()["results"]

    assert mine["open_offers"] == 0
    assert mine["best_offer"] is None
    assert client.get(DESK).json()["open_offers"] == 0


def test_sold_and_taken_down_stay_on_her_desk(
    client: Client, service: FakeService, agreement: Any
) -> None:
    listing = listed(client)
    seller = listing.seller
    assert seller is not None
    client.force_login(seller)

    Listing.objects.filter(pk=listing.pk).update(status=ListingStatus.SOLD)
    assert [item["status"] for item in client.get(LISTINGS).json()["results"]] == ["sold"]
    assert client.get(DESK).json() == {"live": 0, "sold": 1, "open_offers": 0, "in_vault": 0}

    Listing.objects.filter(pk=listing.pk).update(status=ListingStatus.WITHDRAWN)
    assert [item["status"] for item in client.get(LISTINGS).json()["results"]] == ["withdrawn"]

    Listing.objects.filter(pk=listing.pk).update(status=ListingStatus.DRAFT)
    assert client.get(LISTINGS).json()["results"] == []  # never a draft


def test_never_anyone_elses(client: Client, service: FakeService, agreement: Any) -> None:
    listed(client)
    client.force_login(buyer("someone@example.com"))

    assert client.get(LISTINGS).json()["results"] == []
    assert client.get(DESK).json() == {"live": 0, "sold": 0, "open_offers": 0, "in_vault": 0}


def test_members_only() -> None:
    assert Client().get(LISTINGS).status_code in (401, 403)
    assert Client().get(DESK).status_code in (401, 403)
