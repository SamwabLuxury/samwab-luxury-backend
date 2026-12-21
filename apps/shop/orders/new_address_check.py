"""A new delivery address asks for her password or two-step code again (build E60).

Hassan's case (18 Dec): a phone is stolen while signed in; the thief adds an address and
orders with the saved card. So an order sent by courier to an address she has never had
an order delivered to needs a recent proof that it is her: her password or her two-step
code, at sign-in or again, within ``NEW_ADDRESS_PROOF_SECONDS``. Addresses she has
shipped to before, and collecting at the vault, need nothing more.

"Shipped to before": an earlier order of hers that was paid (any status but waiting for
payment or cancelled) whose kept copy has the same street, postal code and country.
"""

import time
from typing import Any

from allauth.account import app_settings as allauth_settings
from allauth.account.internal.flows.login import get_authentication_records
from allauth.account.internal.flows.reauthentication import get_reauthentication_flows
from django.conf import settings
from django.http import HttpRequest

from apps.platform.core.exceptions import AppError
from apps.shop.orders import address_copy
from apps.shop.orders.enums import OrderStatus
from apps.shop.orders.models import Order
from apps.users.accounts.models import User
from apps.users.addresses.models import Address

# Proofs that it is her. A sign-in link or Google alone don't prove she holds the phone.
PROOF_METHODS = {"password", "mfa"}
NEVER_PAID = (OrderStatus.PENDING_PAYMENT, OrderStatus.CANCELLED)
WAYS = {"password": "Your password", "mfa": "The code from your authenticator app"}


class NewAddressNeedsProofError(AppError):
    """HTTP 403 ``reauthentication_required``: confirm it's you, then order again.

    ``errors`` lists how she can, one entry each: ``{"field": "password" | "mfa",
    "code": "available"}``.
    Send her password to allauth's ``/auth/reauthenticate`` or her code to
    ``/mfa/reauthenticate``, then place the order again with a new idempotency key.
    """

    status_code = 403
    code = "reauthentication_required"
    message = "For your safety, confirm it's you before we send an order to a new address."


def _key(parts: dict[str, Any]) -> tuple[str, ...]:
    def norm(value: Any) -> str:
        return " ".join(str(value or "").lower().replace(",", " ").replace(".", " ").split())

    return tuple(norm(parts.get(part)) for part in ("line1", "line2", "postal_code", "country"))


def shipped_to_before(user: User, address: Address) -> bool:
    wanted = _key({part: getattr(address, part) for part in address_copy.PARTS})
    earlier = (
        Order.objects.filter(buyer=user)
        .exclude(status__in=NEVER_PAID)
        .exclude(shipping_address__isnull=True)
        .only("shipping_address")
    )
    for order in earlier.iterator():
        parts = address_copy.read(order.shipping_address)
        if parts is not None and _key(parts) == wanted:
            return True
    return False


def proved_recently(request: HttpRequest, user: User) -> bool:
    """Her password or two-step code, at sign-in or again, in the last few minutes."""
    now = time.time()
    return any(
        record.get("method") in PROOF_METHODS
        and now - float(record.get("at", 0)) < settings.NEW_ADDRESS_PROOF_SECONDS
        for record in get_authentication_records(request, user)
    )


def ways_to_prove(user: User) -> list[str]:
    """``password`` and/or ``mfa``: what allauth can take from her again."""
    flows = get_reauthentication_flows(user)
    ids = {flow["id"] for flow in flows}
    ways = []
    if "reauthenticate" in ids and "password" in allauth_settings.REAUTHENTICATION_METHODS:
        ways.append("password")
    if "mfa_reauthenticate" in ids:
        ways.append("mfa")
    return ways


def check(request: HttpRequest, user: User, address: Address | None) -> None:
    """Raise ``NewAddressNeedsProofError`` when this order needs her to prove it's her."""
    if not settings.NEW_ADDRESS_NEEDS_PROOF or address is None:
        return
    if shipped_to_before(user, address) or proved_recently(request, user):
        return
    ways = ways_to_prove(user)
    if not ways:
        return  # nothing she could prove it with (no password, no two-step): never stuck
    raise NewAddressNeedsProofError(
        errors=[{"field": way, "code": "available", "message": WAYS[way]} for way in ways]
    )
