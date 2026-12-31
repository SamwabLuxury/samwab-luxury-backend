"""A very low price waits for staff before buyers see the bag (build E77; the ML
engineer, 27 Dec 2026: a price far under the market is a common sign of a fake).

When she lists at under 60% of the low end of the range in force (a specialist's range
first, else the service's or past sales'), the listing is made but not published. Staff
see it in "Bags to review" and either put it live or withdraw it from Listings. With no
range (a specialist hasn't set one yet) nothing is held.

She is told only that we are checking her price; never why it might be a fake.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.inventory.submissions.models import SellSubmission
from apps.platform.audit import services as audit
from apps.platform.core.exceptions import AppError
from apps.users.accounts.models import User

SHARE = Decimal("0.6")  # under this share of the low end, the listing waits

# What she reads on the listed screen while it waits (no reason given).
SELLER_MESSAGE = (
    "We're checking your price before buyers see your bag. We'll email you when it's live, "
    "usually within a working day."
)


class NotHeldError(AppError):
    status_code = 409
    code = "listing_not_held"
    message = "This listing isn't waiting for a price check."


def low_end(submission: SellSubmission) -> int | None:
    """The low end of the range in force, in cents, or None with no range."""
    from apps.shop.pricing.services import latest

    found = latest(submission)
    if found is None:
        return None
    in_force = found.range_minor()
    return in_force[0] if in_force else None


def too_low(submission: SellSubmission, ask_minor: int) -> int | None:
    """The low end it is held against, when her price is under 60% of it; else None."""
    low = low_end(submission)
    if low is None or low <= 0:
        return None
    return low if Decimal(ask_minor) < SHARE * Decimal(low) else None


def is_held(submission: SellSubmission) -> bool:
    return submission.price_held_at is not None and submission.price_released_at is None


@transaction.atomic
def release(submission: SellSubmission, *, by: User) -> SellSubmission:
    """Staff checked the price: the listing goes live and she is told."""
    from apps.inventory.submissions import emails
    from apps.shop.listings.enums import ListingStatus
    from apps.shop.listings.services import publish_listing

    found = SellSubmission.objects.select_for_update(of=("self",)).get(pk=submission.pk)
    if not is_held(found) or found.listing is None:
        raise NotHeldError()
    if found.listing.status == ListingStatus.DRAFT:
        publish_listing(found.listing, by=by)
    found.price_released_at, found.price_released_by = timezone.now(), by
    found.save(update_fields=["price_released_at", "price_released_by", "updated_at"])
    emails.queue(found, "listed", str(found.listing_id))
    audit.record("price_hold_released", found, by=by, changes={"listing": str(found.listing_id)})
    return found
