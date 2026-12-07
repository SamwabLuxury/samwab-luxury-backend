"""Changes to users. Views call these; they never change a user themselves."""

from typing import Any

from django.db import transaction

from apps.platform.audit import services as audit
from apps.users.accounts.models import User

# The profile fields a user may change about herself.
PROFILE_FIELDS = (
    "first_name",
    "last_name",
    "country",
    "locale",
    "timezone",
    "whatsapp_number",
    "receipt_name",
    "billing_address",
)
# Not a column: the houses she follows, by brand slug (build E35).
FOLLOWED_HOUSES = "followed_house_slugs"


@transaction.atomic
def update_profile(*, user: User, changes: dict[str, Any]) -> User:
    """Change the user's own profile. ``changes`` has already been validated."""
    changes = dict(changes)
    houses = changes.pop(FOLLOWED_HOUSES, None)
    unknown = set(changes) - set(PROFILE_FIELDS)
    if unknown:
        raise ValueError(f"Not profile fields: {sorted(unknown)}")
    if houses is not None:
        _set_followed_houses(user, houses)
    if not changes:
        return user

    for field, value in changes.items():
        setattr(user, field, value)
    user.save(update_fields=[*changes, "updated_at"])
    return user


def _set_followed_houses(user: User, slugs: list[str]) -> None:
    """Make her followed houses exactly ``slugs`` (already checked to exist)."""
    from apps.inventory.catalog.models import Brand
    from apps.users.accounts.models import FollowedHouse

    wanted = {brand.pk: brand for brand in Brand.objects.filter(slug__in=slugs)}
    user.followed_houses.exclude(brand_id__in=wanted).delete()
    have = set(user.followed_houses.values_list("brand_id", flat=True))
    FollowedHouse.objects.bulk_create(
        FollowedHouse(user=user, brand=brand) for pk, brand in wanted.items() if pk not in have
    )


# ---------- staff changes in the admin site ----------

# Never in an audit event: the password hash, and the login time, which changes on its own.
_NOT_AUDITED = ("password", "last_login")
# Roles are groups, so a role given or taken shows up here.
_AUDITED_LISTS = ("groups", "user_permissions")


def staff_view_of(user: User) -> audit.Snapshot:
    """What an audit event records about an account: details, flags, roles and permissions."""
    return audit.snapshot(user, exclude=_NOT_AUDITED, many=_AUDITED_LISTS)


def record_staff_edit(user: User, *, before: audit.Snapshot | None, by: User) -> None:
    """Record an account a staff member added (``before`` is ``None``) or changed."""
    audit.record_saved(user, before=before, by=by, exclude=_NOT_AUDITED, many=_AUDITED_LISTS)
