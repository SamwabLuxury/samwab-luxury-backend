"""Import the team's stock sheet and photo zip (build E24).

Staff keep stock in a Google Sheet ("Samwab Luxury stock and pricing"; its Stock tab
has one row per item, with an item code such as SW-0006) and the photos in one
folder per item, named with the code. They download the sheet as .xlsx, zip the
photo folders, and upload both in the admin (or run ``manage.py import_stock``).

Three steps, each its own function, so the admin can show the plan before anything
is saved:

1. ``read_sheet`` and ``PhotoZip`` read the two files.
2. ``plan`` decides, row by row, what would be imported, and why not when not.
3. ``run`` imports the ready rows: for each, a piece (with the row's item code in
   ``stock_code``), its photos in number order and a draft listing at the asking
   price. Each row is saved whole or not at all.

Not done here, on purpose: moving pieces into the vault and checking them. Those
record a real place and a real check, so staff do them (they can tick many pieces
at once). Brands and categories are matched, never created, so a typo in the sheet
cannot add a brand whose web name can never change.

Safety: openpyxl reads the sheet with defusedxml installed (its docs: guards
against XML bombs). Zip members are read in memory by name and never written to
disk, so a name such as ../x cannot reach outside; each photo is size-checked
before it is read and then goes through ``photos.prepare`` like any upload.
"""

import re
import time
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from typing import IO, Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q

from apps.inventory.catalog.enums import ConditionGrade, Department
from apps.inventory.catalog.models import Brand, Category
from apps.inventory.pieces import photos as photo_checks
from apps.inventory.pieces import services as pieces
from apps.inventory.pieces.enums import MediaKind, Source
from apps.inventory.pieces.models import Piece
from apps.platform.core.exceptions import AppError
from apps.shop.listings import services as listings
from apps.shop.listings.enums import Fulfilment
from apps.shop.listings.models import Listing
from apps.users.accounts.models import User

DOWNLOAD_HINT = "In Google Sheets, use File → Download → Microsoft Excel (.xlsx)."
PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
CODE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,19}$")
NUMBERED = re.compile(r"^(?P<code>.+?)-(?P<number>\d+)$")
AMOUNT = re.compile(r"^\d{1,3}(,\d{3})*(\.\d{1,2})?$|^\d+(\.\d{1,2})?$")

# The Stock tab's columns this import reads, by their header text.
COLUMNS = (
    "Item code",
    "Category",
    "Brand",
    "Model / design",
    "Department",
    "Main colour",
    "Material",
    "Hardware",
    "Size / measurements",
    "Year or era",
    "Condition",
    "Flaws",
    "Comes with",
    "Serial / date code (staff only)",
    "Source",
    "Country held",
    "Currency",
    "Cost price",
    "Asking price",
    "Status",
)

COUNTRIES = {
    "US": "US", "USA": "US", "UNITED STATES": "US", "UNITED STATES OF AMERICA": "US",
    "NG": "NG", "NIGERIA": "NG",
    "GB": "GB", "UK": "GB", "UNITED KINGDOM": "GB", "ENGLAND": "GB",
}  # fmt: skip


class StockFileError(AppError):
    """One of the two uploaded files cannot be used. Says what to upload instead."""

    code = "stock_file_rejected"


@dataclass(frozen=True)
class SheetRow:
    number: int  # the row number staff see in the sheet
    cells: dict[str, str]

    @property
    def code(self) -> str:
        return self.cells["Item code"].upper()


@dataclass
class Plan:
    code: str
    number: int
    title: str = ""
    photos: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    piece_fields: dict[str, Any] = field(default_factory=dict)
    ask_minor: int = 0
    done: bool = False  # imported by an earlier run

    @property
    def ready(self) -> bool:
        return not self.reasons


@dataclass
class Result:
    imported: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    left: int = 0


# ---------- 1. reading the files ----------


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_sheet(file: IO[bytes]) -> list[SheetRow]:
    """The Stock tab's filled rows. Columns are found by header, in any order."""
    from openpyxl import load_workbook

    try:
        book = load_workbook(file, read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as error:
        raise StockFileError(f"This is not an .xlsx file. {DOWNLOAD_HINT}") from error
    try:
        if "Stock" not in book.sheetnames:
            raise StockFileError(f"The file has no Stock tab. {DOWNLOAD_HINT}")
        lines = book["Stock"].iter_rows(values_only=True)
        headers = [_text(cell) for cell in next(lines, ())]
        missing = [name for name in COLUMNS if name not in headers]
        if missing:
            raise StockFileError(f"The Stock tab is missing these columns: {', '.join(missing)}.")
        rows = []
        for number, line in enumerate(lines, start=2):
            cells = {name: _text(line[headers.index(name)]) for name in COLUMNS}
            if any(cells.values()):
                rows.append(SheetRow(number, cells))
        return rows
    finally:
        book.close()


class PhotoZip:
    """The photos, found by item code: a folder named with the code, or files named
    CODE-1.jpg, CODE-2.jpg... anywhere. Each item's photos are in number order."""

    def __init__(self, file: IO[bytes] | str) -> None:
        try:
            self.archive = zipfile.ZipFile(file)
        except zipfile.BadZipFile as error:
            raise StockFileError("The photos file is not a .zip file.") from error
        members = [info for info in self.archive.infolist() if not info.is_dir()]
        limit = settings.STOCK_IMPORT_MAX_FILES
        if len(members) > limit:
            raise StockFileError(f"The zip has more than {limit} files. Split it in two.")
        found: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for info in members:
            path = PurePosixPath(info.filename)
            hidden = any(part.startswith((".", "__MACOSX")) for part in path.parts)
            if hidden or path.suffix.lower() not in PHOTO_TYPES:
                continue
            numbered = NUMBERED.match(path.stem)
            number = int(numbered["number"]) if numbered else 0
            owners = {numbered["code"].upper()} if numbered else set()
            if len(path.parts) > 1:
                owners.add(path.parts[-2].upper())
            for code in owners:
                found[code].append((number, info.filename))
        self._found = {code: [name for _, name in sorted(names)] for code, names in found.items()}

    def close(self) -> None:
        self.archive.close()

    def names_for(self, code: str) -> list[str]:
        return self._found.get(code.upper(), [])

    def read(self, name: str) -> bytes:
        """The member's bytes; one larger than a photo may be is refused unread."""
        limit = settings.PHOTO_MAX_BYTES
        with self.archive.open(name) as member:
            data = member.read(limit + 1)  # the size in the zip's header can lie
        if len(data) > limit:
            raise photo_checks.PhotoRejectedError("too_large")
        return data


# ---------- 2. deciding what to import ----------


def _amount(text: str) -> int | None:
    """ "$1,500.00" -> 150000 cents. None when it is not a positive amount."""
    cleaned = text.removeprefix("$").strip()
    if not AMOUNT.match(cleaned):
        return None
    try:
        cents = int(Decimal(cleaned.replace(",", "")) * 100)
    except InvalidOperation:  # pragma: no cover - the pattern allows only digits
        return None
    return cents or None


def _choice(text: str, choices: type[Any], what: str, reasons: list[str]) -> str:
    by_label = {label.lower(): value for value, label in choices.choices}
    if not text:
        reasons.append(f"No {what.lower()}.")
        return ""
    if text.lower() not in by_label:
        names = ", ".join(label for _, label in choices.choices)
        reasons.append(f"{what} {text} is not one of {names}.")
        return ""
    return str(by_label[text.lower()])


def _brand(name: str, reasons: list[str]) -> Brand | None:
    if not name:
        reasons.append("No brand.")
        return None
    brand = Brand.objects.filter(
        Q(name__iexact=name) | Q(slug__iexact=name), is_active=True
    ).first()
    if brand is None:
        reasons.append(f"Brand {name} is not in the admin yet (Catalog and prices → Brands).")
    return brand


def _category(name: str, reasons: list[str]) -> Category | None:
    if not name:
        reasons.append("No category.")
        return None
    spellings = {name, name.removesuffix("s"), f"{name}s"}
    match = Q()
    for spelling in spellings:
        match |= Q(name__iexact=spelling) | Q(slug__iexact=spelling)
    category = Category.objects.filter(match, is_active=True).order_by("sort_order").first()
    if category is None:
        reasons.append(
            f"Category {name} is not in the admin yet (Catalog and prices → Categories)."
        )
    return category


def _country(text: str, reasons: list[str]) -> str:
    if not text:
        reasons.append("No country held.")
        return ""
    first = text.split(",")[0].strip().upper()
    code = COUNTRIES.get(first) or COUNTRIES.get(text.strip().upper())
    if code is None:
        reasons.append(f"Country held {text}: use a two-letter code such as US.")
        return ""
    return code


def _description(cells: dict[str, str], year: int | None) -> str:
    parts = [
        ("Material", cells["Material"]),
        ("Hardware", cells["Hardware"]),
        ("Size", cells["Size / measurements"]),
        ("Comes with", cells["Comes with"]),
        ("Flaws", cells["Flaws"]),
        ("Era", "" if year else cells["Year or era"]),
    ]
    return " ".join(f"{label}: {value.rstrip('.')}." for label, value in parts if value)


def _plan_row(row: SheetRow, photos: PhotoZip, house: User | None) -> Plan:
    cells, reasons = row.cells, []
    planned = Plan(code=row.code, number=row.number)
    if not CODE.match(row.code):
        reasons.append(f"Item code {cells['Item code']} should look like SW-0006.")
    status = cells["Status"]
    if not status:
        reasons.append("No status: set it to Draft when the item is ready.")
    elif status.lower() != "draft":
        reasons.append(f"Status is {status}: only Draft rows are imported.")
    brand = _brand(cells["Brand"], reasons)
    category = _category(cells["Category"], reasons)
    model = cells["Model / design"]
    if not model:
        reasons.append("No model / design.")
    grade = _choice(cells["Condition"], ConditionGrade, "Condition", reasons)
    department = _choice(cells["Department"], Department, "Department", reasons)
    ask = _amount(cells["Asking price"])
    if not cells["Asking price"]:
        reasons.append("No asking price.")
    elif ask is None:
        reasons.append(f"Asking price {cells['Asking price']} is not an amount.")
    cost = _amount(cells["Cost price"]) if cells["Cost price"] else None
    if cells["Cost price"] and cost is None:
        reasons.append(f"Cost price {cells['Cost price']} is not an amount.")
    currency = cells["Currency"].upper() or "USD"
    if currency != "USD":
        reasons.append(f"Prices must be in USD for now; this row is in {currency}.")
    source = cells["Source"].lower()
    if not source:
        reasons.append("No source.")
    elif source == "consigned":
        reasons.append("Consigned items are not imported: their owners list them (a later build).")
    elif source != "house stock":
        reasons.append(f"Source {cells['Source']} is not House stock.")
    elif house is None:
        reasons.append("No house account: ask an owner to mark Samwab's own account as one.")
    country = _country(cells["Country held"], reasons)
    planned.photos = photos.names_for(row.code)
    if not planned.photos:
        reasons.append(f"No photos for {row.code} in the zip.")

    year_text = cells["Year or era"]
    year = int(year_text) if year_text.isdigit() and len(year_text) == 4 else None
    colour = cells["Main colour"]
    named = " ".join(part for part in (cells["Brand"], model) if part)
    planned.title = ", ".join(part for part in (named, colour) if part)
    planned.reasons = reasons
    planned.ask_minor = ask or 0
    planned.piece_fields = {
        "stock_code": row.code,
        "title": planned.title[:200],
        "brand": brand,
        "category": category,
        "department": department,
        "condition_grade": grade,
        "description": _description(cells, year),
        "production_year": year,
        "serial_or_date_code": cells["Serial / date code (staff only)"][:40],
        "source": Source.HOUSE_STOCK,
        "current_owner": house,
        "home_country": country,
        "acquisition_cost_minor": cost,
    }
    return planned


def plan(rows: list[SheetRow], photos: PhotoZip) -> list[Plan]:
    """What ``run`` would do with each row. Nothing is saved."""
    house = User.objects.filter(is_house_account=True).order_by("created_at").first()
    imported = dict(Piece.objects.exclude(stock_code="").values_list("stock_code", "title"))
    where: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        where[row.code].append(row.number)
    plans = []
    for row in rows:
        if row.code in imported:
            plans.append(
                Plan(
                    code=row.code,
                    number=row.number,
                    title=imported[row.code],
                    photos=photos.names_for(row.code),
                    reasons=[f"Already imported: {imported[row.code]}."],
                    done=True,
                )
            )
        elif len(where[row.code]) > 1:
            numbers = " and ".join(str(n) for n in where[row.code])
            plans.append(
                Plan(row.code, row.number, reasons=[f"Item code {row.code} is on rows {numbers}."])
            )
        else:
            plans.append(_plan_row(row, photos, house))
    return plans


# ---------- 3. importing ----------


def _plain(error: ValidationError) -> str:
    messages = []
    for name, problems in error.message_dict.items():
        label = (
            getattr(Piece._meta.get_field(name), "verbose_name", name) if name != "__all__" else ""
        )
        text = " ".join(problems)
        messages.append(f"{str(label).capitalize()}: {text}" if label else text)
    return " ".join(messages)


def _import_one(planned: Plan, photos: PhotoZip, by: User) -> None:
    prepared = []
    for name in planned.photos:
        try:
            prepared.append(photo_checks.prepare(ContentFile(photos.read(name))))
        except photo_checks.PhotoRejectedError as rejected:
            raise AppError(f"Photo {name}: {rejected.message}") from rejected
    with transaction.atomic():
        try:
            piece = pieces.register_piece(Piece(**planned.piece_fields), by=by)
        except ValidationError as invalid:
            raise AppError(_plain(invalid)) from invalid
        for photo in prepared:
            pieces.add_photo(piece, photo, kind=MediaKind.LISTING, by=by)
        listing = Listing(
            piece=piece, fulfilment=Fulfilment.FROM_VAULT, ask_minor=planned.ask_minor
        )
        listings.create_listing(listing, by=by)


def run(plans: list[Plan], photos: PhotoZip, *, by: User, seconds: float | None = None) -> Result:
    """Import the ready rows, in sheet order.

    With ``seconds``, it stops starting new rows once that much time has passed
    (the live site ends a request after 30 seconds) and reports how many are left;
    the first ready row is always imported, so each call makes progress;
    running it again carries on, because imported rows are then marked done.
    """
    result = Result()
    todo = [planned for planned in plans if planned.ready]
    started = time.monotonic()
    for index, planned in enumerate(todo):
        # The first row always runs, so every press of Continue makes progress.
        if index and seconds is not None and time.monotonic() - started > seconds:
            result.left = len(todo) - index
            break
        try:
            _import_one(planned, photos, by)
        except AppError as problem:
            result.failed[planned.code] = problem.message
        else:
            result.imported.append(planned.code)
    return result
