"""The admin's Import stock page (build E24): Shop → Pieces for sale → Import stock.

1. Staff upload the stock sheet (.xlsx) and the photo zip; the page shows, row by
   row, what would be imported and why not when not. Nothing is saved yet.
2. They press Import. The page imports rows until ``STOCK_IMPORT_SECONDS`` have
   passed (the live site ends a request at 30 seconds), then shows how many are
   left and a Continue button. Imported rows are skipped next time, so Continue
   carries on where it stopped.

Between the steps the two files wait in ``STOCK_IMPORT_DIR/<token>/``, with the
uploader's id, so only they can use them. The folder is removed when the import
is finished; folders older than a day are removed at the next upload. If the
site restarted in between (Render wipes its disk), staff upload the files again.
"""

import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.admin import AdminSite
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import UploadedFile
from django.http import HttpRequest, HttpResponse
from django.template.response import TemplateResponse
from django.urls import reverse

from apps.shop.listings import stock_import as stock
from apps.users.accounts.models import User

TEMPLATE = "admin/listings/stock_import.html"
TOKEN = re.compile(r"^[0-9a-f]{32}$")
NEEDED = ("pieces.add_piece", "listings.add_listing")
SHEET, PHOTOS, OWNER = "sheet.xlsx", "photos.zip", "owner.txt"
DAY = 24 * 3600


def _folder(token: str) -> Path:
    return Path(settings.STOCK_IMPORT_DIR) / token


def _clear_old() -> None:
    root = Path(settings.STOCK_IMPORT_DIR)
    if not root.exists():
        return
    for folder in root.iterdir():
        if time.time() - folder.stat().st_mtime > DAY:
            shutil.rmtree(folder, ignore_errors=True)


def _keep(request: HttpRequest) -> str:
    _clear_old()
    token = uuid.uuid4().hex
    folder = _folder(token)
    folder.mkdir(parents=True)
    for name, field in ((SHEET, "sheet"), (PHOTOS, "photos")):
        upload: UploadedFile[Any] = request.FILES[field]  # type: ignore[assignment]
        with (folder / name).open("wb") as out:
            for chunk in upload.chunks():
                out.write(chunk)
    (folder / OWNER).write_text(str(request.user.pk))
    return token


def _kept(request: HttpRequest, token: str) -> Path | None:
    """The upload's folder, if the token is well formed, still there and theirs."""
    if not TOKEN.match(token):
        return None
    folder = _folder(token)
    owner = folder / OWNER
    if not owner.exists() or owner.read_text() != str(request.user.pk):
        return None
    return folder


def _read(folder: Path) -> tuple[list[stock.Plan], stock.PhotoZip]:
    with (folder / SHEET).open("rb") as file:
        rows = stock.read_sheet(file)
    photos = stock.PhotoZip(str(folder / PHOTOS))
    return stock.plan(rows, photos), photos


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def page(request: HttpRequest, admin_site: AdminSite) -> HttpResponse:
    if not request.user.has_perms(NEEDED):
        raise PermissionDenied
    context: dict[str, Any] = {
        **admin_site.each_context(request),
        "title": "Import stock",
        "listings_page": reverse("admin:listings_listing_changelist"),
        "pieces_page": reverse("admin:pieces_piece_changelist"),
    }
    step = request.POST.get("step", "")
    if request.method == "POST" and step == "check":
        context.update(_check(request))
    elif request.method == "POST" and step == "import":
        context.update(_import(request))
    return TemplateResponse(request, TEMPLATE, context)


def _check(request: HttpRequest) -> dict[str, Any]:
    missing = [
        message
        for field, message in (
            ("sheet", "Choose the stock sheet (.xlsx)."),
            ("photos", "Choose the photos (.zip)."),
        )
        if field not in request.FILES
    ]
    if missing:
        return {"errors": missing}
    token = _keep(request)
    try:
        plans, photos = _read(_folder(token))
    except stock.StockFileError as problem:
        shutil.rmtree(_folder(token), ignore_errors=True)
        return {"errors": [problem.message]}
    photos.close()
    ready = sum(p.ready for p in plans)
    return {
        "plans": plans,
        "token": token if ready else "",
        "button": f"Import {_count(ready, 'piece')}",
    }


def _import(request: HttpRequest) -> dict[str, Any]:
    token = request.POST.get("token", "")
    folder = _kept(request, token)
    if folder is None:
        return {"errors": ["The uploaded files are no longer here. Upload the two files again."]}
    staff: User = request.user  # type: ignore[assignment]
    plans, photos = _read(folder)
    result = stock.run(plans, photos, by=staff, seconds=settings.STOCK_IMPORT_SECONDS)
    photos.close()
    plans, photos = _read(folder)  # the rows as they are now, imported ones marked
    photos.close()
    if not result.left:
        shutil.rmtree(folder, ignore_errors=True)
    news = [f"Imported {_count(len(result.imported), 'piece')} as drafts."]
    if result.failed:
        news.append(f"{_count(len(result.failed), 'row')} could not be imported (see below).")
    if result.left:
        news.append(f"{result.left} left: press Continue.")
    return {
        "result": result,
        "news": " ".join(news),
        "plans": plans,
        "token": token if result.left else "",
        "button": "Continue",
    }
