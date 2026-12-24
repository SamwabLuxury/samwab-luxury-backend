"""Price candidates from the photo service (build E52; the ML team's guide, section 10).

Every Monday the ML team's price job finds recent sales of our designs and posts
them, signed, to ``POST /internal/comparable-candidates/``. We keep each one as a
pending candidate; staff approve it in the admin (Money, "Price candidates") before
it becomes a past sale that price ranges use. Nothing goes live by itself.

- One row per ``source_listing_id``: seen again, a pending row takes the newest facts
  and a decided one is left alone (both count as duplicates).
- A slug we don't know is kept for staff to place; the batch is never refused for it.
- An item we can't use (no id, a price of 0, not USD, a future date, an unknown kind
  or grade) is skipped and counted; only an unreadable or unsigned batch is refused,
  because any refusal stops that week's run.
- Asking prices (``kind: asking``) are kept apart and never become past sales.
"""

import json
from datetime import date
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.intelligence.ml import client
from apps.intelligence.ml.exceptions import MlSignatureInvalidError
from apps.inventory.catalog import ml_slugs
from apps.inventory.catalog.enums import ConditionGrade, SaleSource
from apps.inventory.catalog.models import Brand, Category, ComparableSale, ProductModel
from apps.platform.audit import services as audit
from apps.platform.core.money import DEFAULT_CURRENCY
from apps.shop.pricing.exceptions import (
    CandidateNotApprovableError,
    CandidatesNotUnderstoodError,
)
from apps.shop.pricing.models import CandidateKind, CandidateStatus, ComparableCandidate
from apps.users.accounts.models import User

MAX_BATCH = 500

# What a later sighting of a pending candidate refreshes.
_REFRESHED = (
    "price_minor",
    "sold_on",
    "source_url",
    "accessories",
    "match_confidence",
    "raw_title",
    "agent_version",
    "condition_grade",
)


def receive(body: bytes, signature: str | None) -> dict[str, int]:
    """Check and store one batch. Answers ``{"stored", "duplicates", "skipped"}``."""
    if not client.signature_is_valid(body, signature):
        raise MlSignatureInvalidError()
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError) as error:
        raise CandidatesNotUnderstoodError() from error
    items = data.get("candidates") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > MAX_BATCH:
        raise CandidatesNotUnderstoodError()
    if not all(isinstance(item, dict) for item in items):
        raise CandidatesNotUnderstoodError()

    counts = {"stored": 0, "duplicates": 0, "skipped": 0}
    with transaction.atomic():
        for item in items:
            fields = _clean(item)
            if fields is None:
                counts["skipped"] += 1
                continue
            counts["stored" if _store(fields) else "duplicates"] += 1
    return counts


def _clean(item: dict[str, Any]) -> dict[str, Any] | None:
    """The fields of one usable candidate, or None to skip it."""
    listing_id = str(item.get("source_listing_id") or "").strip()[:200]
    price = item.get("price_minor")
    sold_on = parse_date(str(item.get("sold_on") or "")) if item.get("sold_on") else None
    kind = item.get("kind", CandidateKind.SOLD)
    grade = item.get("condition_grade") or ""
    if (
        not listing_id
        or not isinstance(price, int)
        or isinstance(price, bool)
        or price <= 0
        or str(item.get("currency") or DEFAULT_CURRENCY) != DEFAULT_CURRENCY
        or sold_on is None
        or sold_on > date.today()
        or kind not in CandidateKind.values
        or grade not in ("", *ConditionGrade.values)
    ):
        return None
    confidence = item.get("match_confidence")
    accessories = item.get("accessories")
    brand_slug = str(item.get("brand") or "")[:80]
    design_slug = str(item.get("product_model") or "")[:120]
    category_slug = str(item.get("category") or "")[:80]
    url = str(item.get("source_url") or "")
    return {
        "source_listing_id": listing_id,
        "kind": kind,
        "brand_slug": brand_slug,
        "product_model_slug": design_slug,
        "category_slug": category_slug,
        "condition_grade": grade,
        "price_minor": price,
        "sold_on": sold_on,
        "source": str(item.get("source") or "marketplace")[:40],
        "source_url": url[:2000] if url.startswith(("https://", "http://")) else "",
        "accessories": [str(each) for each in accessories] if isinstance(accessories, list) else [],
        "match_confidence": float(confidence)
        if isinstance(confidence, int | float) and not isinstance(confidence, bool)
        else None,
        "raw_title": str(item.get("raw_title") or "")[:500],
        "agent_version": str(item.get("agent_version") or "")[:80],
    }


def _store(fields: dict[str, Any]) -> bool:
    """Saves a new candidate (True), or refreshes a pending one already seen (False)."""
    found = (
        ComparableCandidate.objects.select_for_update()
        .filter(source_listing_id=fields["source_listing_id"])
        .first()
    )
    if found is not None:
        found.times_seen += 1
        found.last_seen_at = timezone.now()
        changed = ["times_seen", "last_seen_at", "updated_at"]
        if found.status == CandidateStatus.PENDING:
            for name in _REFRESHED:
                setattr(found, name, fields[name])
            changed += list(_REFRESHED)
        found.save(update_fields=changed)
        return False
    design = (
        ProductModel.objects.select_related("brand", "category")
        .filter(brand__slug=ml_slugs.ours(fields["brand_slug"]), slug=fields["product_model_slug"])
        .first()
        if fields["brand_slug"] and fields["product_model_slug"]
        else None
    )
    brand = design.brand if design else Brand.objects.filter(slug=fields["brand_slug"]).first()
    category = (
        design.category
        if design
        else Category.objects.filter(slug=fields["category_slug"]).first()
        if fields["category_slug"]
        else None
    )
    ComparableCandidate.objects.create(
        **fields, brand=brand, product_model=design, category=category
    )
    return True


def _decidable(found: ComparableCandidate) -> ComparableCandidate:
    locked = ComparableCandidate.objects.select_for_update().get(pk=found.pk)
    if locked.status != CandidateStatus.PENDING:
        raise CandidateNotApprovableError(
            f"This candidate is already {locked.get_status_display().lower()}."
        )
    return locked


def approve(found: ComparableCandidate, *, by: User) -> ComparableSale:
    """Make a pending sold candidate a past sale (source: marketplace)."""
    with transaction.atomic():
        locked = _decidable(found)
        if locked.kind == CandidateKind.ASKING:
            raise CandidateNotApprovableError(
                "This is an asking price, not a sale: it never becomes a past sale."
            )
        if locked.brand is None or locked.category is None:
            raise CandidateNotApprovableError(
                "Choose its brand and category first: we don't know "
                f"“{locked.brand_slug or '—'} / {locked.category_slug or '—'}”."
            )
        design = locked.product_model
        sale = ComparableSale.objects.create(
            brand=locked.brand,
            category=locked.category,
            product_model=design,
            department=design.department if design else "",
            condition_grade=locked.condition_grade,
            price_minor=locked.price_minor,
            sold_on=locked.sold_on,
            source=SaleSource.MARKETPLACE,
            source_url=locked.source_url,
        )
        locked.status = CandidateStatus.APPROVED
        locked.comparable_sale = sale
        locked.decided_by = by
        locked.decided_at = timezone.now()
        locked.save(
            update_fields=["status", "comparable_sale", "decided_by", "decided_at", "updated_at"]
        )
        audit.record("approved", locked, by=by, changes={"comparable_sale": str(sale.pk)})
    found.refresh_from_db()
    return sale


def reject(found: ComparableCandidate, *, by: User) -> None:
    with transaction.atomic():
        locked = _decidable(found)
        locked.status = CandidateStatus.REJECTED
        locked.decided_by = by
        locked.decided_at = timezone.now()
        locked.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
        audit.record("rejected", locked, by=by)
    found.refresh_from_db()
