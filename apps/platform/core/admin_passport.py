"""Passport-first lists in the admin (build A2, `admin-design-plan.md`).

Every piece carries a passport once verified, and staff find pieces by its number
("Nº 0000 49" on the card). So the piece, listing and order lists lead with it, and
their search boxes find a passport number however it is typed: "Nº 0000 49",
"0000 49", "000049" or "49".
"""

import re
from typing import Any

from django.db.models import Q, QuerySet
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

# "Nº 0000 49", "No. 49", "#49", "0000 49": an optional prefix, then digits and spaces.
_TYPED = re.compile(r"^\s*(?:n[º°o]\.?|#)?\s*([\d ]{1,9})\s*$", re.IGNORECASE)
NONE_YET = "No passport yet"


def printed(number: int) -> str:
    """As on the card: at least six digits, the last two set apart ("0000 49")."""
    digits = f"{number:06d}"
    return f"{digits[:-2]} {digits[-2:]}"


def typed_number(term: str) -> int | None:
    """The passport number in what staff typed, or ``None`` if it is not one."""
    match = _TYPED.match(term)
    if not match:
        return None
    digits = match.group(1).replace(" ", "")
    if not digits or int(digits) < 1:
        return None
    return int(digits)


def passport_cell(passport: Any) -> SafeString:
    """The passport number with the gold hairline, or a quiet "No passport yet"."""
    if passport is None:
        return format_html('<span class="samwab-passport samwab-passport-none">{}</span>', NONE_YET)
    return format_html(
        '<span class="samwab-passport">Nº {}</span>', printed(passport.passport_number)
    )


def passport_cells(passports: list[Any]) -> SafeString:
    """Several pieces' passports, one per line (an order with a bag of pieces)."""
    if not passports:
        return passport_cell(None)
    return format_html_join("", "{}", ((passport_cell(p),) for p in passports))


def search_by_passport(
    queryset: QuerySet[Any], found: QuerySet[Any], term: str, path: str
) -> QuerySet[Any]:
    """``found`` (the admin's own search) plus the rows whose passport is the typed number.

    ``path`` leads from the list's model to the passport number, such as
    ``passport__passport_number`` for pieces.
    """
    number = typed_number(term)
    if number is None:
        return found
    return found | queryset.filter(Q(**{path: number}))
