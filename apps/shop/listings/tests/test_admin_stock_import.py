"""The admin's Import stock page (build E24): upload, check, import, continue."""

import re
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.inventory.catalog.tests.helpers import make_brand, make_category
from apps.inventory.pieces.models import Piece
from apps.inventory.pieces.tests.helpers import make_house
from apps.inventory.pieces.tests.stock_files import photo_zip, row, sheet
from apps.shop.listings.models import Listing
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db

PAGE = "admin:listings_listing_import_stock"


@pytest.fixture(autouse=True)
def setup(settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    settings.STOCK_IMPORT_DIR = tmp_path / "imports"
    make_house()
    make_brand("Christian Dior")
    make_category("Bag", default_hs_code="420221")


@pytest.fixture
def clerk_client(client: Client) -> Client:
    admin_login(client, make_staff("intake@samwab.com", "intake_staff"))
    return client


def upload(client: Client, *rows: dict, **folders: int):  # type: ignore[no-untyped-def, type-arg]
    return client.post(
        reverse(PAGE),
        {
            "step": "check",
            "sheet": SimpleUploadedFile("stock.xlsx", sheet(*rows)),
            "photos": SimpleUploadedFile("photos.zip", photo_zip(**folders)),
        },
    )


def token_of(response) -> str:  # type: ignore[no-untyped-def]
    return str(response.context["token"])


def test_intake_staff_see_the_upload_form(clerk_client: Client) -> None:
    page = clerk_client.get(reverse(PAGE)).content.decode()

    assert "Import stock" in page
    assert 'name="sheet"' in page
    assert 'name="photos"' in page


def test_staff_who_cannot_add_pieces_and_listings_are_refused(client: Client) -> None:
    admin_login(client, make_staff("reviewer@samwab.com", "reviewer"))

    assert client.get(reverse(PAGE)).status_code == 403


def test_checking_shows_the_plan_and_saves_nothing(clerk_client: Client) -> None:
    response = upload(
        clerk_client, row(), row(**{"Item code": "SW-0007", "Brand": "Gucci"}), SW_0006=2
    )

    page = response.content.decode()
    assert response.status_code == 200
    assert "SW-0006" in page
    assert "Christian Dior Saddle bag (Oblique), Navy" in page
    assert "Brand Gucci is not in the admin yet" in page
    assert "Import 1 piece" in page
    assert not Piece.objects.exists()


def test_importing_creates_the_pieces_and_drafts(clerk_client: Client) -> None:
    token = token_of(upload(clerk_client, row(), SW_0006=2))

    response = clerk_client.post(reverse(PAGE), {"step": "import", "token": token})

    page = response.content.decode()
    assert "Imported 1 piece" in page
    assert Listing.objects.get().status == "draft"
    assert Piece.objects.get().photos.count() == 2
    assert "Pieces for sale" in page  # where to go next
    assert "Will be imported" not in page  # the table shows the rows as they are now
    assert "Already imported: Christian Dior Saddle bag (Oblique), Navy." not in page
    assert re.search(r">\s*Imported\s*<", page)  # the row's label


def test_the_uploaded_files_are_removed_when_the_import_is_finished(
    clerk_client: Client, settings: Any
) -> None:
    token = token_of(upload(clerk_client, row(), SW_0006=1))
    folder = settings.STOCK_IMPORT_DIR / token
    assert (folder / "sheet.xlsx").exists()

    clerk_client.post(reverse(PAGE), {"step": "import", "token": token})

    assert not folder.exists()


def test_when_time_runs_out_staff_press_continue(clerk_client: Client, settings) -> None:  # type: ignore[no-untyped-def]
    settings.STOCK_IMPORT_SECONDS = -1  # time is up after the first row
    rows = [row(**{"Item code": code}) for code in ("SW-0001", "SW-0002")]
    token = token_of(upload(clerk_client, *rows, SW_0001=1, SW_0002=1))

    first = clerk_client.post(reverse(PAGE), {"step": "import", "token": token})

    assert "1 left" in first.content.decode()
    assert "Continue" in first.content.decode()
    assert Piece.objects.count() == 1

    clerk_client.post(reverse(PAGE), {"step": "import", "token": token})
    clerk_client.post(reverse(PAGE), {"step": "import", "token": token})

    assert Piece.objects.count() == 2
    assert not (settings.STOCK_IMPORT_DIR / token).exists()


def test_a_bad_file_is_explained(clerk_client: Client) -> None:
    response = clerk_client.post(
        reverse(PAGE),
        {
            "step": "check",
            "sheet": SimpleUploadedFile("stock.csv", b"Item code\nSW-0006\n"),
            "photos": SimpleUploadedFile("photos.zip", photo_zip(SW_0006=1)),
        },
    )

    assert "This is not an .xlsx file." in response.content.decode()


def test_both_files_are_needed(clerk_client: Client) -> None:
    response = clerk_client.post(reverse(PAGE), {"step": "check"})

    page = response.content.decode()
    assert "Choose the stock sheet (.xlsx)." in page
    assert "Choose the photos (.zip)." in page


@pytest.mark.parametrize("token", ["../../etc", "0" * 32, ""])
def test_an_unknown_or_odd_token_asks_for_the_files_again(clerk_client: Client, token: str) -> None:
    response = clerk_client.post(reverse(PAGE), {"step": "import", "token": token})

    assert "Upload the two files again" in response.content.decode()
    assert not Piece.objects.exists()


def test_another_staff_member_cannot_run_your_upload(clerk_client: Client, client: Client) -> None:
    token = token_of(upload(clerk_client, row(), SW_0006=1))
    other = Client()
    admin_login(other, make_staff("intake2@samwab.com", "intake_staff"))

    response = other.post(reverse(PAGE), {"step": "import", "token": token})

    assert "Upload the two files again" in response.content.decode()
    assert not Piece.objects.exists()


def test_the_home_page_offers_the_import(clerk_client: Client) -> None:
    page = clerk_client.get(reverse("admin:index")).content.decode()

    assert reverse(PAGE) in page


def test_old_uploads_are_cleared_away(clerk_client: Client, settings) -> None:  # type: ignore[no-untyped-def]
    import os
    import time

    stale = settings.STOCK_IMPORT_DIR / ("a" * 32)
    stale.mkdir(parents=True)
    (stale / "sheet.xlsx").write_bytes(b"x")
    day_ago = time.time() - 2 * 24 * 3600
    os.utime(stale, (day_ago, day_ago))

    upload(clerk_client, row(), SW_0006=1)

    assert not stale.exists()


def test_the_menu_shows_the_import_only_to_those_who_may_use_it(client: Client) -> None:
    admin_login(client, make_staff("intake@samwab.com", "intake_staff"))
    assert reverse(PAGE) in client.get(reverse("admin:index")).content.decode()

    reviewer = Client()
    admin_login(reviewer, make_staff("reviewer@samwab.com", "reviewer"))
    assert reverse(PAGE) not in reviewer.get(reverse("admin:index")).content.decode()


def test_the_item_code_is_for_staff_only(clerk_client: Client) -> None:
    from apps.inventory.pieces.api.serializers import PublicPieceSerializer

    token = token_of(upload(clerk_client, row(), SW_0006=1))
    clerk_client.post(reverse(PAGE), {"step": "import", "token": token})
    piece = Piece.objects.get()

    found = clerk_client.get(reverse("admin:pieces_piece_changelist"), {"q": "sw-0006"})
    edit = clerk_client.get(reverse("admin:pieces_piece_change", args=[piece.pk]))

    assert piece.title in found.content.decode()
    assert 'value="SW-0006"' in edit.content.decode()
    assert "stock_code" not in PublicPieceSerializer().fields


def test_rows_that_fail_are_listed_with_their_reason(clerk_client: Client, settings: Any) -> None:
    settings.PHOTO_MAX_BYTES = 10
    token = token_of(upload(clerk_client, row(), SW_0006=1))

    page = clerk_client.post(reverse(PAGE), {"step": "import", "token": token}).content.decode()

    assert "1 row could not be imported" in page
    assert "This photo is too large" in page
