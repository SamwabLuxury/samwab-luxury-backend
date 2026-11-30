"""Stock sheets and photo zips for the import tests, made in memory.

``sheet`` writes an .xlsx shaped like the team's Google Sheet ("Samwab Luxury stock
and pricing", downloaded as .xlsx): a "How to fill" tab first, then the "Stock" tab
with one header row and one row per item.
"""

import io
import zipfile
from typing import Any

from openpyxl import Workbook

from apps.inventory.pieces.tests import images

HEADERS = (
    "Item code",
    "Photo",
    "Photo folder link",
    "Category",
    "Brand",
    "Model / design",
    "Department",
    "Main colour",
    "Colour code",
    "Second colour",
    "Material",
    "Hardware",
    "Size / measurements",
    "Year or era",
    "Condition",
    "Flaws",
    "Comes with",
    "Serial / date code (staff only)",
    "Source",
    "Owner (if consigned)",
    "Where it is now",
    "Country held",
    "Currency",
    "Cost price",
    "Asking price",
    "Lowest accepted price",
    "Commission %",
    "Status",
    "Notes",
)


def row(**cells: Any) -> dict[str, Any]:
    """A ready row (the Dior Saddle on the team's sheet); ``cells`` change it."""
    ready = {
        "Item code": "SW-0006",
        "Category": "Bag",
        "Brand": "Christian Dior",
        "Model / design": "Saddle bag (Oblique)",
        "Department": "Women",
        "Main colour": "Navy",
        "Material": "Oblique jacquard canvas, leather strap",
        "Hardware": "Gold",
        "Size / measurements": "25.5 x 20 x 6.5 cm",
        "Condition": "Excellent",
        "Comes with": "Tags attached, Authentication card",
        "Serial / date code (staff only)": "",
        "Source": "House stock",
        "Where it is now": "With owner",
        "Country held": "USA, Illionois",
        "Currency": "USD",
        "Cost price": 1770,
        "Asking price": 3200,
        "Status": "Draft",
    }
    ready.update(cells)
    return ready


def sheet(*rows: dict[str, Any], headers: tuple[str, ...] = HEADERS, tab: str = "Stock") -> bytes:
    book = Workbook()
    book.active.title = "How to fill"
    book.active.append(["Samwab Luxury stock and pricing"])
    stock = book.create_sheet(tab)
    stock.append(list(headers))
    for cells in rows:
        stock.append([cells.get(header) for header in headers])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def photo_zip(files: dict[str, bytes] | None = None, /, **folders: int) -> bytes:
    """A zip of photos. ``SW_0006=3`` adds a folder SW-0006 with SW-0006-1.jpg to -3.jpg."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for folder, count in folders.items():
            code = folder.replace("_", "-")
            for number in range(1, count + 1):
                archive.writestr(f"{code}/{code}-{number}.jpg", images.jpeg((120, 90)))
        for name, content in (files or {}).items():
            archive.writestr(name, content)
    return out.getvalue()
