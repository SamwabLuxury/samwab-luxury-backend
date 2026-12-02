"""The copy of the delivery address an order keeps (build E29).

An order keeps the address as it was when she ordered, never a link to her address
book (she may change or delete it later). The copy is stored encrypted, as one text
(``Order.shipping_address``). From E29 that text is JSON with the address's parts,
so the Order confirmed page can show them ("DELIVERING TO"). Orders placed before
E29 hold plain lines with empty parts dropped, which cannot be split back into
parts reliably: ``read`` gives ``None`` for those rather than guess.
"""

import json
from typing import Any

from apps.users.addresses.models import Address

PARTS = ("recipient_name", "line1", "line2", "city", "region", "postal_code", "country", "phone")


def write(address: Address) -> str:
    """The text to store on the order: every part, empty ones as ``""``."""
    return json.dumps({part: getattr(address, part) or "" for part in PARTS}, ensure_ascii=False)


def read(text: str | None) -> dict[str, str] | None:
    """The parts of a stored copy, or ``None`` when there is none or it is pre-E29."""
    if not text:
        return None
    try:
        parts: Any = json.loads(text)
    except ValueError:
        return None
    if not isinstance(parts, dict) or set(parts) != set(PARTS):
        return None
    return {part: str(parts[part]) for part in PARTS}
