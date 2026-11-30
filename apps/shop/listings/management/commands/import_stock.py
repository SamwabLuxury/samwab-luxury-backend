"""Import the stock sheet and photo zip from a terminal (build E24).

    python manage.py import_stock stock.xlsx photos.zip --by you@samwabluxury.com [--check]

The same import as the admin's Import stock page (apps/shop/listings/stock_import.py),
without its time limit: for large uploads, run it from your machine with the live
site's DATABASE_URL and CLOUDINARY_URL in your .env. ``--check`` shows the plan
and saves nothing. Rows already imported are skipped, so running it twice is safe.
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.shop.listings import stock_import as stock
from apps.users.accounts.models import User

NEEDED = ("pieces.add_piece", "listings.add_listing")


def _photos(n: int) -> str:
    return f"{n} photo{'' if n == 1 else 's'}"


class Command(BaseCommand):
    help = "Import the stock sheet (.xlsx) and photo zip as pieces with draft listings."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("sheet")
        parser.add_argument("photos")
        parser.add_argument("--by", required=True, help="The staff member doing the import.")
        parser.add_argument("--check", action="store_true", help="Show the plan; save nothing.")

    def handle(self, *args: Any, **options: Any) -> None:
        user = User.objects.filter(email__iexact=options["by"], is_staff=True).first()
        if user is None or not user.has_perms(NEEDED):
            raise CommandError(f"No staff member {options['by']} who may add pieces and listings.")
        try:
            with open(options["sheet"], "rb") as file:
                rows = stock.read_sheet(file)
            photos = stock.PhotoZip(options["photos"])
        except stock.StockFileError as problem:
            raise CommandError(problem.message) from problem
        try:
            plans = stock.plan(rows, photos)
            for planned in plans:
                if planned.ready:
                    line = f"ready  {planned.title} ({_photos(len(planned.photos))})"
                else:
                    line = f"{'done' if planned.done else 'skipped'}  {' '.join(planned.reasons)}"
                self.stdout.write(f"{planned.code}  {line}")
            if options["check"]:
                return
            result = stock.run(plans, photos, by=user)
        finally:
            photos.close()
        for code, reason in result.failed.items():
            self.stdout.write(f"{code}  failed  {reason}")
        count = len(result.imported)
        self.stdout.write(f"Imported {count} piece{'' if count == 1 else 's'} as drafts.")
