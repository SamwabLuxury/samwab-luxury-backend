"""Writes to addresses."""

from typing import Any

from django.db import transaction

from apps.users.accounts.models import User
from apps.users.addresses.exceptions import AddressLimitError, DefaultAddressNeededError
from apps.users.addresses.models import Address

# Enough for home, office, family and friends; stops one account filling the table.
MAX_ADDRESSES = 20


@transaction.atomic
def add_address(user: User, **fields: Any) -> Address:
    """Save a new address. The first one becomes the default; a new default replaces the old.

    The user's row is locked so two requests at once cannot both pass the limit or
    both become the default.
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
    return address


@transaction.atomic
def update_address(address: Address, **fields: Any) -> Address:
    """Change an address (build E33). ``is_default: true`` makes it the default and the
    old one not; the default cannot be switched off directly (choose another instead).
    Orders keep their own copy of the address, so past orders never change."""
    User.objects.select_for_update().filter(pk=address.user_id).first()
    current = Address.objects.get(pk=address.pk)
    make_default = fields.pop("is_default", None)
    if make_default is False and current.is_default:
        raise DefaultAddressNeededError()
    for name, value in fields.items():
        setattr(current, name, value)
    if make_default:
        Address.objects.filter(user_id=current.user_id, is_default=True).exclude(
            pk=current.pk
        ).update(is_default=False)
        current.is_default = True
    current.full_clean()
    current.save()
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
