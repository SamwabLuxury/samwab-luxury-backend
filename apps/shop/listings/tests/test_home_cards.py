"""Build E28: the home page's shop cards, as on the Figma Home of 1 Dec.

Each card: ITEM "Nº SW-0003", CHECKED "LegitApp", CUSTODY "Illinois, USA", YEAR;
"FEATURED · 4 OF 8"; tiles NEW ONLY and BACK IN THE VAULT THIS WEEK.
"""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client, override_settings
from django.utils import timezone

from apps.inventory.pieces.enums import CustodyStatus, VerificationStatus
from apps.inventory.pieces.models import Piece
from apps.platform.audit.models import AuditEvent
from apps.shop.listings import services
from apps.shop.listings.models import Listing
from apps.shop.listings.tests.helpers import make_admin, make_live_listing, ready_piece
from apps.users.accounts.tests.helpers import admin_login

pytestmark = pytest.mark.django_db

LISTINGS = "/api/v1/listings/"


def card(listing: Listing) -> dict[str, Any]:
    response = Client().get(f"{LISTINGS}{listing.pk}/")
    assert response.status_code == 200, response.content
    data: dict[str, Any] = response.json()
    return data


def verified(**fields: Any) -> Listing:
    listing = make_live_listing(ready_piece(**fields))
    Piece.objects.filter(pk=listing.piece_id).update(
        verification_status=VerificationStatus.VERIFIED
    )
    return listing


def titles(response: Any) -> list[str]:
    return [row["piece"]["title"] for row in response.json()["results"]]


# ---------- the card's facts ----------


def test_the_card_shows_the_item_code() -> None:
    listing = make_live_listing(ready_piece(stock_code="SW-0003"))

    assert card(listing)["piece"]["item_code"] == "SW-0003"


def test_a_piece_without_a_code_has_none() -> None:
    assert card(make_live_listing())["piece"]["item_code"] is None


def test_a_verified_piece_says_who_checked_it() -> None:
    listing = verified(check_reference="E-48213")

    piece = card(listing)["piece"]

    assert piece["checked_with"] == "LegitApp"  # the owners' service, the default
    assert piece["check_reference"] == "E-48213"


def test_an_unverified_piece_says_nothing_about_a_check() -> None:
    piece = card(make_live_listing(ready_piece(check_reference="E-1")))["piece"]

    assert piece["checked_with"] is None
    assert piece["check_reference"] is None


def test_a_piece_samwab_checked_alone_names_no_service() -> None:
    piece = card(verified(checked_with="", check_reference="E-1"))["piece"]

    assert piece["checked_with"] is None
    assert piece["check_reference"] is None


def test_a_piece_in_the_vault_is_kept_in_illinois() -> None:
    listing = make_live_listing()

    assert card(listing)["piece"]["custody_place"] == "Illinois, USA"


def test_the_vault_place_is_a_setting() -> None:
    listing = make_live_listing()

    with override_settings(VAULT_PLACE="Delaware, USA"):
        assert card(listing)["piece"]["custody_place"] == "Delaware, USA"
    with override_settings(VAULT_PLACE=""):
        assert card(listing)["piece"]["custody_place"] is None


def test_a_piece_out_of_the_vault_has_no_custody_place() -> None:
    listing = make_live_listing()
    Piece.objects.filter(pk=listing.piece_id).update(custody_status=CustodyStatus.IN_TRANSIT)

    assert card(listing)["piece"]["custody_place"] is None


def test_the_year_is_on_the_card() -> None:
    assert (
        card(make_live_listing(ready_piece(production_year=2019)))["piece"]["production_year"]
        == 2019
    )
    assert card(make_live_listing())["piece"]["production_year"] is None  # shown as "—"


# ---------- featured ----------


def test_featured_pieces_say_so_and_can_be_asked_for(client: Client) -> None:
    plain = make_live_listing()
    star = make_live_listing(ready_piece(title="Classic Flap Wallet on Chain"))
    services.set_featured(star, featured=True, by=make_admin())

    response = client.get(LISTINGS, {"featured": "true"})

    assert titles(response) == ["Classic Flap Wallet on Chain"]
    assert response.json()["count"] == 1
    assert card(star)["is_featured"] is True
    assert card(plain)["is_featured"] is False
    assert len(client.get(LISTINGS).json()["results"]) == 2


def test_featuring_is_recorded_and_can_be_undone() -> None:
    listing = make_live_listing()
    admin = make_admin()

    services.set_featured(listing, featured=True, by=admin)
    services.set_featured(listing, featured=True, by=admin)  # no change
    services.set_featured(listing, featured=False, by=admin)

    listing.refresh_from_db()
    assert listing.is_featured is False
    changes = AuditEvent.objects.filter(object_id=listing.pk, action="listings.listing.changed")
    assert changes.count() == 2


def test_staff_feature_a_piece_from_the_listing_page(client: Client) -> None:
    listing = make_live_listing()
    admin_login(client, make_admin())
    page = f"/admin/listings/listing/{listing.pk}/change/"
    form = {
        "piece": str(listing.piece_id),
        "fulfilment": listing.fulfilment,
        "ask_minor": "12500.00",
        "is_featured": "on",
        "price_changes-TOTAL_FORMS": "0",
        "price_changes-INITIAL_FORMS": "0",
        "price_adjustments-TOTAL_FORMS": "0",
        "price_adjustments-INITIAL_FORMS": "0",
    }

    response = client.post(page, form)

    assert response.status_code == 302, response.content.decode()[:3000]
    listing.refresh_from_db()
    assert listing.is_featured
    listed = client.get("/admin/listings/listing/", {"is_featured__exact": "1"})
    assert listing.piece.title in listed.content.decode()


# ---------- the home tiles ----------


def test_back_in_the_vault_this_week(client: Client) -> None:
    make_live_listing(ready_piece(title="Speedy 30"))
    old = make_live_listing(ready_piece(title="Kelly 28, Gold Togo"))
    Listing.objects.filter(pk=old.pk).update(published_at=timezone.now() - timedelta(days=8))

    response = client.get(LISTINGS, {"new_this_week": "true"})

    assert titles(response) == ["Speedy 30"]
    assert response.json()["count"] == 1
    facets = client.get(f"{LISTINGS}facets/", {"new_this_week": "true"}).json()
    assert facets["total"] == 1


def test_new_only_is_the_new_condition(client: Client) -> None:
    make_live_listing(ready_piece(title="Boxed Birkin", condition_grade="new"))
    make_live_listing(ready_piece(title="Worn Kelly", condition_grade="good"))

    response = client.get(LISTINGS, {"condition_min": "new"})

    assert titles(response) == ["Boxed Birkin"]
