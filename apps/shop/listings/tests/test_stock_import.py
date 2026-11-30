"""Importing the team's stock sheet and photo zip (build E24).

Each ready row becomes a piece with its photos and a draft listing. Rows that are
not ready are skipped with a reason staff can act on. Running it again never makes
a second copy: the sheet's item code is kept on the piece.
"""

import io
import zipfile

import pytest

from apps.inventory.catalog.tests.helpers import make_brand, make_category
from apps.inventory.pieces.models import Piece
from apps.inventory.pieces.tests import images
from apps.inventory.pieces.tests.helpers import make_house, make_owner
from apps.inventory.pieces.tests.stock_files import HEADERS, photo_zip, row, sheet
from apps.platform.audit.models import AuditEvent
from apps.shop.listings import stock_import as stock
from apps.shop.listings.models import Listing
from apps.users.accounts.tests.helpers import make_staff

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def catalog() -> None:
    make_house()
    make_brand("Christian Dior")
    make_brand("Louis Vuitton")
    make_category("Bag", default_hs_code="420221")


@pytest.fixture
def clerk():  # type: ignore[no-untyped-def]
    return make_staff("intake@samwab.com", "intake_staff")


def read(*rows: dict, **folders: int) -> tuple[list[stock.SheetRow], stock.PhotoZip]:  # type: ignore[type-arg]
    return (
        stock.read_sheet(io.BytesIO(sheet(*rows))),
        stock.PhotoZip(io.BytesIO(photo_zip(**folders))),
    )


def plans_for(*rows: dict, **folders: int) -> list[stock.Plan]:  # type: ignore[type-arg]
    return stock.plan(*read(*rows, **folders))


def reasons(*rows: dict, **folders: int) -> list[str]:  # type: ignore[type-arg]
    [only] = plans_for(*rows, **folders)
    return only.reasons


# ---------- reading the files ----------


def test_the_stock_tab_is_read_by_its_headers_not_their_order() -> None:
    shuffled = tuple(reversed(HEADERS))
    [found] = stock.read_sheet(io.BytesIO(sheet(row(), headers=shuffled)))

    assert found.code == "SW-0006"
    assert found.cells["Brand"] == "Christian Dior"
    assert found.number == 2  # the sheet's own row number, as staff see it


def test_empty_rows_are_left_out() -> None:
    rows = stock.read_sheet(io.BytesIO(sheet(row(), {}, row(**{"Item code": "SW-0007"}))))

    assert [r.code for r in rows] == ["SW-0006", "SW-0007"]


def test_numbers_and_text_cells_both_read_as_text() -> None:
    [found] = stock.read_sheet(io.BytesIO(sheet(row(**{"Asking price": 1500.0}))))

    assert found.cells["Asking price"] == "1500"


def test_whole_numbers_stored_as_decimals_read_without_a_point() -> None:
    assert stock._text(1500.0) == "1500"
    assert stock._text(1500.5) == "1500.5"
    assert stock._text(None) == ""


def test_a_file_that_is_not_xlsx_is_refused_in_plain_words() -> None:
    with pytest.raises(stock.StockFileError, match=r"File → Download → Microsoft Excel"):
        stock.read_sheet(io.BytesIO(b"Item code,Brand\nSW-0006,Dior\n"))


def test_a_workbook_without_a_stock_tab_is_refused() -> None:
    with pytest.raises(stock.StockFileError, match="no Stock tab"):
        stock.read_sheet(io.BytesIO(sheet(row(), tab="Sheet1")))


def test_missing_columns_are_named() -> None:
    headers = tuple(h for h in HEADERS if h not in ("Brand", "Asking price"))

    with pytest.raises(stock.StockFileError, match="missing these columns: Brand, Asking price"):
        stock.read_sheet(io.BytesIO(sheet(row(), headers=headers)))


def test_a_photos_file_that_is_not_a_zip_is_refused() -> None:
    with pytest.raises(stock.StockFileError, match=r"not a \.zip"):
        stock.PhotoZip(io.BytesIO(b"not a zip"))


def test_photos_are_found_by_folder_and_put_in_number_order() -> None:
    files = {f"SW-0006/SW-0006-{n}.jpg": b"x" for n in (10, 2, 1)}
    files |= {"SW-0006/.DS_Store": b"x", "__MACOSX/SW-0006/._SW-0006-1.jpg": b"x"}
    files |= {"SW-0006/notes.txt": b"x"}
    photos = stock.PhotoZip(io.BytesIO(photo_zip(files)))

    assert photos.names_for("sw-0006") == [
        "SW-0006/SW-0006-1.jpg",
        "SW-0006/SW-0006-2.jpg",
        "SW-0006/SW-0006-10.jpg",
    ]


def test_loose_photos_named_by_code_are_found_too() -> None:
    photos = stock.PhotoZip(
        io.BytesIO(photo_zip({"all/SW-0007-2.jpg": b"x", "SW-0007-1.JPG": b"x"}))
    )

    assert photos.names_for("SW-0007") == ["SW-0007-1.JPG", "all/SW-0007-2.jpg"]


def test_a_zip_with_too_many_files_is_refused(settings) -> None:  # type: ignore[no-untyped-def]
    settings.STOCK_IMPORT_MAX_FILES = 3

    with pytest.raises(stock.StockFileError, match="more than 3 files"):
        stock.PhotoZip(io.BytesIO(photo_zip(SW_0006=4)))


# ---------- deciding what to import ----------


def test_a_ready_row_is_planned_with_its_title_and_photos() -> None:
    [planned] = plans_for(row(), SW_0006=3)

    assert planned.ready
    assert planned.title == "Christian Dior Saddle bag (Oblique), Navy"
    assert len(planned.photos) == 3


@pytest.mark.parametrize(
    ("cells", "reason"),
    [
        ({"Status": ""}, "No status: set it to Draft when the item is ready."),
        ({"Status": "Sold"}, "Status is Sold: only Draft rows are imported."),
        ({"Brand": ""}, "No brand."),
        (
            {"Brand": "Vintage Miu Miu"},
            "Brand Vintage Miu Miu is not in the admin yet (Catalog and prices → Brands).",
        ),
        ({"Category": ""}, "No category."),
        (
            {"Category": "Watch"},
            "Category Watch is not in the admin yet (Catalog and prices → Categories).",
        ),
        ({"Model / design": ""}, "No model / design."),
        ({"Condition": ""}, "No condition."),
        (
            {"Condition": "Mint"},
            "Condition Mint is not one of New, Excellent, Very good, Good, Fair.",
        ),
        ({"Department": ""}, "No department."),
        ({"Department": "Kids"}, "Department Kids is not one of Women, Men, Unisex."),
        ({"Asking price": ""}, "No asking price."),
        ({"Asking price": "about 900"}, "Asking price about 900 is not an amount."),
        ({"Asking price": 0}, "Asking price 0 is not an amount."),
        ({"Cost price": "free"}, "Cost price free is not an amount."),
        ({"Currency": "NGN"}, "Prices must be in USD for now; this row is in NGN."),
        ({"Source": ""}, "No source."),
        (
            {"Source": "Consigned"},
            "Consigned items are not imported: their owners list them (a later build).",
        ),
        ({"Source": "Gift"}, "Source Gift is not House stock."),
        ({"Country held": ""}, "No country held."),
        ({"Country held": "Atlantis"}, "Country held Atlantis: use a two-letter code such as US."),
        ({"Item code": "SW 0006!"}, "Item code SW 0006! should look like SW-0006."),
    ],
)
def test_a_row_that_is_not_ready_says_why(cells: dict, reason: str) -> None:  # type: ignore[type-arg]
    assert reason in reasons(row(**cells), SW_0006=1)


def test_the_title_has_no_gaps_when_a_part_is_missing() -> None:
    [planned] = plans_for(row(**{"Model / design": "", "Main colour": "Red"}))

    assert planned.title == "Christian Dior, Red"


def test_every_reason_for_a_row_is_listed_at_once() -> None:
    found = reasons(row(Brand="", Condition=""))

    assert found == ["No brand.", "No condition.", "No photos for SW-0006 in the zip."]


@pytest.mark.parametrize(
    ("typed", "code"),
    [
        ("USA, Illionois", "US"),
        ("United States", "US"),
        ("us", "US"),
        ("Nigeria", "NG"),
        ("NG", "NG"),
        ("United Kingdom", "GB"),
        ("UK", "GB"),
    ],
)
def test_usual_ways_of_writing_a_country_are_understood(typed: str, code: str) -> None:
    [planned] = plans_for(row(**{"Country held": typed}), SW_0006=1)

    assert planned.ready
    assert planned.piece_fields["home_country"] == code


def test_names_match_the_admin_whatever_the_case_or_plural() -> None:
    [planned] = plans_for(row(Brand="christian dior", Category="Bags"), SW_0006=1)

    assert planned.ready


def test_a_retired_brand_is_not_used() -> None:
    from apps.inventory.catalog.models import Brand

    Brand.objects.filter(name="Christian Dior").update(is_active=False)

    assert "Brand Christian Dior is not in the admin yet" in reasons(row(), SW_0006=1)[0]


def test_an_item_code_used_twice_in_the_sheet_is_skipped_both_times() -> None:
    plans = plans_for(row(), row(), SW_0006=1)

    assert [p.reasons for p in plans] == [["Item code SW-0006 is on rows 2 and 3."]] * 2


def test_a_row_already_imported_is_marked_done_not_failed() -> None:
    piece = Piece.objects.create(
        stock_code="SW-0006",
        title="Dior Saddle",
        brand=make_brand("Dior"),
        category=make_category("Bags"),
        department="women",
        source="house_stock",
        home_country="US",
        current_owner=make_house(),
    )

    [planned] = plans_for(row(), SW_0006=1)

    assert not planned.ready
    assert planned.done
    assert len(planned.photos) == 1
    assert planned.reasons == [f"Already imported: {piece.title}."]


def test_the_piece_fields_come_from_the_row() -> None:
    [planned] = plans_for(
        row(
            Flaws="Light rubbing on two corners",
            **{"Year or era": 2019, "Serial / date code (staff only)": "MA0128"},
        ),
        SW_0006=1,
    )

    fields = planned.piece_fields
    assert fields["department"] == "women"
    assert fields["condition_grade"] == "excellent"
    assert fields["source"] == "house_stock"
    assert fields["acquisition_cost_minor"] == 177_000
    assert fields["production_year"] == 2019
    assert fields["serial_or_date_code"] == "MA0128"
    assert fields["stock_code"] == "SW-0006"
    assert fields["description"] == (
        "Material: Oblique jacquard canvas, leather strap. Hardware: Gold. "
        "Size: 25.5 x 20 x 6.5 cm. Comes with: Tags attached, Authentication card. "
        "Flaws: Light rubbing on two corners."
    )
    assert planned.ask_minor == 320_000


def test_an_era_that_is_not_a_year_goes_into_the_description() -> None:
    [planned] = plans_for(row(**{"Year or era": "1990s"}), SW_0006=1)

    assert planned.piece_fields["production_year"] is None
    assert planned.piece_fields["description"].endswith("Era: 1990s.")


def test_prices_typed_with_commas_and_a_dollar_sign_are_read() -> None:
    [planned] = plans_for(row(**{"Asking price": "$1,500.00", "Cost price": ""}), SW_0006=1)

    assert planned.ask_minor == 150_000
    assert planned.piece_fields["acquisition_cost_minor"] is None


# ---------- importing ----------


def test_a_ready_row_becomes_a_piece_with_photos_and_a_draft_listing(clerk) -> None:  # type: ignore[no-untyped-def]
    rows, photos = read(row(), SW_0006=3)

    result = stock.run(stock.plan(rows, photos), photos, by=clerk)

    assert result.imported == ["SW-0006"]
    piece = Piece.objects.get(stock_code="SW-0006")
    assert piece.title == "Christian Dior Saddle bag (Oblique), Navy"
    assert piece.current_owner.is_house_account
    assert piece.hs_code == "420221"  # from the category
    assert piece.custody_status == "with_owner"
    assert piece.verification_status == "unverified"
    assert [m.sort_order for m in piece.photos.all()] == [1, 2, 3]
    assert {m.kind for m in piece.photos.all()} == {"listing"}
    listing = Listing.objects.get(piece=piece)
    assert listing.status == "draft"
    assert listing.ask_minor == 320_000
    assert listing.fulfilment == "from_vault"
    assert AuditEvent.objects.filter(
        object_id=piece.pk, action="pieces.piece.created", actor=clerk
    ).exists()


def test_rows_that_are_not_ready_are_left_alone(clerk) -> None:  # type: ignore[no-untyped-def]
    rows, photos = read(row(), row(**{"Item code": "SW-0007", "Brand": ""}), SW_0006=1, SW_0007=1)

    result = stock.run(stock.plan(rows, photos), photos, by=clerk)

    assert result.imported == ["SW-0006"]
    assert not Piece.objects.filter(stock_code="SW-0007").exists()


def test_running_it_again_adds_nothing(clerk) -> None:  # type: ignore[no-untyped-def]
    rows, photos = read(row(), SW_0006=2)
    stock.run(stock.plan(rows, photos), photos, by=clerk)

    again = stock.run(stock.plan(rows, photos), photos, by=clerk)

    assert again.imported == []
    assert Piece.objects.count() == 1
    assert Listing.objects.count() == 1


def test_a_bad_photo_stops_only_its_own_piece(clerk) -> None:  # type: ignore[no-untyped-def]
    files = {"SW-0007/SW-0007-1.jpg": images.jpeg(), "SW-0007/SW-0007-2.jpg": b"not a photo"}
    rows = stock.read_sheet(io.BytesIO(sheet(row(), row(**{"Item code": "SW-0007"}))))
    photos = stock.PhotoZip(io.BytesIO(photo_zip(files, SW_0006=1)))

    result = stock.run(stock.plan(rows, photos), photos, by=clerk)

    assert result.imported == ["SW-0006"]
    assert result.failed == {
        "SW-0007": "Photo SW-0007/SW-0007-2.jpg: This file is not a photo we can read. "
        "Upload a JPEG, PNG or WebP image."
    }
    assert not Piece.objects.filter(stock_code="SW-0007").exists()


def test_an_oversized_photo_is_refused_before_it_is_read(clerk, settings) -> None:  # type: ignore[no-untyped-def]
    settings.PHOTO_MAX_BYTES = 1000
    rows, photos = read(row(), SW_0006=1)

    result = stock.run(stock.plan(rows, photos), photos, by=clerk)

    assert result.failed["SW-0006"].startswith(
        "Photo SW-0006/SW-0006-1.jpg: This photo is too large"
    )


def test_a_piece_the_database_refuses_is_reported_not_raised(clerk) -> None:  # type: ignore[no-untyped-def]
    rows, photos = read(row(**{"Year or era": 1200}), SW_0006=1)

    result = stock.run(stock.plan(rows, photos), photos, by=clerk)

    assert result.failed["SW-0006"].startswith("Production year: Use a year from")
    assert not Piece.objects.exists()


def test_it_stops_when_time_is_up_and_says_how_many_are_left(clerk, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    clock = iter([0.0, 5.0, 100.0])
    monkeypatch.setattr("apps.shop.listings.stock_import.time.monotonic", lambda: next(clock))
    codes = [f"SW-000{n}" for n in (1, 2, 3)]
    rows, photos = read(*(row(**{"Item code": c}) for c in codes), SW_0001=1, SW_0002=1, SW_0003=1)

    result = stock.run(stock.plan(rows, photos), photos, by=clerk, seconds=10)

    assert result.imported == ["SW-0001", "SW-0002"]
    assert result.left == 1


def test_a_piece_listed_by_someone_else_meanwhile_is_reported(clerk, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from apps.shop.listings.exceptions import PieceAlreadyListedError

    def clash(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise PieceAlreadyListedError()

    monkeypatch.setattr("apps.shop.listings.services.create_listing", clash)
    rows, photos = read(row(), SW_0006=1)

    result = stock.run(stock.plan(rows, photos), photos, by=clerk)

    assert result.failed == {"SW-0006": PieceAlreadyListedError.message}
    assert not Piece.objects.exists()


def test_the_house_account_must_exist(clerk) -> None:  # type: ignore[no-untyped-def]
    from apps.users.accounts.models import User

    User.objects.filter(is_house_account=True).update(is_house_account=False)
    make_owner()

    assert "No house account" in reasons(row(), SW_0006=1)[0]


def test_a_member_name_that_climbs_out_of_the_zip_is_ignored() -> None:
    """Names are only looked up, never written to disk; ../ names are left out anyway."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("../SW-0006/SW-0006-1.jpg", b"x")
    photos = stock.PhotoZip(data)

    assert photos.names_for("SW-0006") == []
