"""Brand slugs as the photo service knows them (build E71).

The ML catalog (``data/ml_catalog.csv``, the ML team, 24 Dec 2026) uses the same slugs as
ours, except where a brand was named differently here first. ``ALIASES`` maps the photo
service's slug to ours; everything sent to the service goes back the other way, so both
sides keep their own names.
"""

from apps.inventory.catalog.models import Brand

# The photo service's slug → ours.
ALIASES = {"dior": "christian-dior"}
_THEIRS = {ours: theirs for theirs, ours in ALIASES.items()}


def ours(slug: object) -> str:
    """The slug we use for one the photo service sent (unknown ones pass through)."""
    text = str(slug or "").strip().lower()
    return ALIASES.get(text, text)


def theirs(brand: Brand | None) -> str | None:
    """The slug to send the photo service for one of our brands."""
    if brand is None:
        return None
    return _THEIRS.get(brand.slug, brand.slug)


def brand_for(slug: object) -> Brand | None:
    """Our brand for a photo-service slug: its own slug first, then the alias."""
    text = str(slug or "").strip().lower()
    if not text:
        return None
    return Brand.objects.filter(slug=text).first() or Brand.objects.filter(slug=ours(text)).first()
