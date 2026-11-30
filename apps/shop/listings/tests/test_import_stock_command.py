"""``manage.py import_stock``: the same import from a terminal, with no time limit."""

import io

import pytest
from django.core.management import CommandError, call_command

from apps.inventory.catalog.tests.helpers import make_brand, make_category
from apps.inventory.pieces.models import Piece
from apps.inventory.pieces.tests.helpers import make_house
from apps.inventory.pieces.tests.stock_files import photo_zip, row, sheet
from apps.users.accounts.tests.helpers import make_staff

pytestmark = pytest.mark.django_db


@pytest.fixture
def files(tmp_path):  # type: ignore[no-untyped-def]
    make_house()
    make_brand("Christian Dior")
    make_category("Bag")
    make_staff("intake@samwab.com", "intake_staff")
    sheet_path, zip_path = tmp_path / "stock.xlsx", tmp_path / "photos.zip"
    sheet_path.write_bytes(sheet(row(), row(**{"Item code": "SW-0007", "Brand": ""})))
    zip_path.write_bytes(photo_zip(SW_0006=1, SW_0007=1))
    return str(sheet_path), str(zip_path)


def run(*args: str) -> str:
    out = io.StringIO()
    call_command("import_stock", *args, stdout=out)
    return out.getvalue()


def test_check_lists_the_plan_and_saves_nothing(files) -> None:  # type: ignore[no-untyped-def]
    out = run(*files, "--by", "intake@samwab.com", "--check")

    assert "SW-0006  ready  Christian Dior Saddle bag (Oblique), Navy (1 photo)" in out
    assert "SW-0007  skipped  No brand." in out
    assert not Piece.objects.exists()


def test_it_imports_the_ready_rows(files) -> None:  # type: ignore[no-untyped-def]
    out = run(*files, "--by", "intake@samwab.com")

    assert "Imported 1 piece as drafts." in out
    assert Piece.objects.get().stock_code == "SW-0006"


def test_failures_are_listed(files, settings) -> None:  # type: ignore[no-untyped-def]
    settings.PHOTO_MAX_BYTES = 10

    out = run(*files, "--by", "intake@samwab.com")

    assert "SW-0006  failed  Photo SW-0006/SW-0006-1.jpg: This photo is too large." in out


def test_the_importer_must_be_a_staff_member_who_may_import(files) -> None:  # type: ignore[no-untyped-def]
    make_staff("reviewer@samwab.com", "reviewer")

    with pytest.raises(CommandError, match=r"No staff member reviewer@samwab\.com who may"):
        run(*files, "--by", "reviewer@samwab.com")


def test_a_bad_file_stops_with_its_reason(files, tmp_path) -> None:  # type: ignore[no-untyped-def]
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"nope")

    with pytest.raises(CommandError, match=r"This is not an \.xlsx file"):
        run(str(bad), files[1], "--by", "intake@samwab.com")
