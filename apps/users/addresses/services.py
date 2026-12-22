"""Writes to addresses."""

from typing import Any

from django.conf import settings
from django.db import transaction
from django.http import HttpRequest

from apps.users.accounts import email_codes
from apps.users.accounts.models import User
from apps.users.addresses.exceptions import AddressLimitError, DefaultAddressNeededError
from apps.users.addresses.models import Address

# Enough for home, office, family and friends; stops one account filling the table.
MAX_ADDRESSES = 20
ALERT_TEMPLATE = "account/email/address_changed"


def _alert_owner(user: User, action: str, address: Address, request: HttpRequest | None) -> None:
    """Tell the account owner an address was added or changed. The email names the city
    and state only, never the street, and goes out only once the change is saved: a
    failed save sends nothing (``on_commit``). The mailer needs the request, so a call
    without one sends nothing (the API views always pass it)."""
    if request is None:
        return
    place = f"{address.city}, {address.region}" if address.region else address.city
    context: dict[str, object] = {
        "user": user,
        "action": action,
        "place": place,
        "button_url": f"{settings.FRONTEND_URL.rstrip('/')}/my-vault/profile/security",
        "button_label": "Check your account security",
    }
    to = user.email
    transaction.on_commit(lambda: email_codes.send_mail(request, ALERT_TEMPLATE, to, context))


@transaction.atomic
def add_address(user: User, *, request: HttpRequest | None = None, **fields: Any) -> Address:
    """Save a new address. The first one becomes the default; a new default replaces the old.

    The user's row is locked so two requests at once cannot both pass the limit or
    both become the default. The owner is emailed once the address is saved.
    """
    User.objects.select_for_update().filter(pk=user.pk).first()
    mine = Address.objects.filter(user=user)
    count = mine.count()
    if count >= MAX_ADDRESSES:
        raise AddressLimitError()
    address = Address(user=user, **fields)
    address.is_default = bool(fields.get("is_default")) or count == 0
    if address.is_default:  # undone with everything else if a check below fails
        mine.filter(is_default=True).update(is_default=False)
    address.full_clean()
    address.save()
    _alert_owner(user, "added", address, request)
    return address


@transaction.atomic
def update_address(
    address: Address, *, request: HttpRequest | None = None, **fields: Any
) -> Address:
    """Change an address (build E33). ``is_default: true`` makes it the default and the
    old one not; the default cannot be switched off directly (choose another instead).
    Orders keep their own copy of the address, so past orders never change.

    The owner is emailed when a detail really changed; switching only the default, or
    saving the same values again, sends nothing."""
    User.objects.select_for_update().filter(pk=address.user_id).first()
    current = Address.objects.get(pk=address.pk)
    make_default = fields.pop("is_default", None)
    if make_default is False and current.is_default:
        raise DefaultAddressNeededError()
    details_changed = any(getattr(current, name) != value for name, value in fields.items())
    for name, value in fields.items():
        setattr(current, name, value)
    if make_default:
        Address.objects.filter(user_id=current.user_id, is_default=True).exclude(
            pk=current.pk
        ).update(is_default=False)
        current.is_default = True
    current.full_clean()
    current.save()
    if details_changed:
        _alert_owner(current.user, "changed", current, request)
    return current


@transaction.atomic
def delete_address(address: Address) -> None:
    """Remove an address (build E33). If it was the default, her newest other address
    becomes the default. Orders keep their own copy, so nothing else changes."""
    User.objects.select_for_update().filter(pk=address.user_id).first()
    was_default = Address.objects.filter(pk=address.pk, is_default=True).exists()
    Address.objects.filter(pk=address.pk).delete()
    if was_default:
        newest = Address.objects.filter(user_id=address.user_id).order_by("-id").first()
        if newest is not None:
            newest.is_default = True
            newest.save(update_fields=["is_default", "updated_at"])
