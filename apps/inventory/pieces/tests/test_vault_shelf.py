"""The vault and shelf a piece sits on (build E33): "Vault 1 · shelf 14-B"."""

from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.test import Client

from apps.inventory.pieces import services
from apps.inventory.pieces.enums import CustodyStatus
from apps.shop.listings.tests.helpers import make_admin, make_live_listing
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db


def shelved(shelf: str = "14-B") -> Any:
    listing = make_live_listing()
    piece = listing.piece
    piece.vault_shelf = shelf
    piece.save(update_fields=["vault_shelf"])
    return listing


def test_the_shop_shows_the_vault_and_shelf(client: Client, settings: Any) -> None:
    settings.VAULT_NAME = "Vault 1"
    listing = shelved()

    piece = client.get(f"/api/v1/listings/{listing.pk}/").json()["piece"]

    assert piece["vault_location"] == "Vault 1 · shelf 14-B"


def test_no_shelf_yet_shows_the_vault_alone(client: Client) -> None:
    listing = shelved("")

    piece = client.get(f"/api/v1/listings/{listing.pk}/").json()["piece"]

    assert piece["vault_location"] == "Vault 1"


def test_leaving_the_vault_clears_the_shelf() -> None:
    piece = shelved().piece

    services.move_custody(piece, to=CustodyStatus.IN_TRANSIT, by=make_admin())

    piece.refresh_from_db()
    assert piece.vault_shelf == ""
    from apps.inventory.pieces.api.serializers import vault_location

    assert vault_location(piece) is None


@pytest.mark.parametrize("shelf", ["-14", "14/B", "x" * 21])
def test_a_shelf_is_letters_numbers_and_dashes(shelf: str) -> None:
    piece = shelved("").piece
    piece.vault_shelf = shelf

    with pytest.raises(ValidationError) as refused:
        piece.full_clean()

    assert "vault_shelf" in refused.value.message_dict


def test_intake_staff_type_the_shelf_on_the_piece_page(client: Client) -> None:
    piece = shelved("").piece
    admin_login(client, make_staff("in@samwab.com", "intake_staff"))

    html = client.get(f"/admin/pieces/piece/{piece.pk}/change/").content.decode()

    assert 'name="vault_shelf"' in html
