"""Coloured status badges and photo thumbnails for admin lists and pages (build E23).

Staff read a list by its colours first: green is good to go (live, paid, verified,
in force), amber needs someone (draft, waiting for payment, unverified), red has
stopped (withdrawn, cancelled, not authentic), gold is done and sold, blue is moving.
The badge is unfold's own label, so it matches the rest of the admin.

Use ``status_column`` for a model field with choices, ``badge`` for anything else.
"""

from collections.abc import Callable, Mapping
from typing import Any

from django.contrib import admin
from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.safestring import SafeString

GOOD, WAITING, STOPPED, DONE, MOVING, PLAIN = "success", "warning", "danger", "primary", "info", ""

# One colour per status, by the stored value. A value not listed is shown plain.
TONES: dict[str, dict[str, str]] = {
    "verification_status": {"verified": GOOD, "unverified": WAITING, "not_authentic": STOPPED},
    "custody_status": {
        "in_vault": GOOD,
        "in_transit": MOVING,
        "at_intake": WAITING,
        "with_owner": PLAIN,
        "with_buyer": DONE,
    },
    "listing_status": {
        "live": GOOD,
        "draft": WAITING,
        "matched": MOVING,
        "sold": DONE,
        "withdrawn": STOPPED,
        "expired": PLAIN,
    },
    "order_status": {
        "paid": GOOD,
        "pending_payment": WAITING,
        "cancelled": STOPPED,
        "refunded": MOVING,
        "shipped": MOVING,
        "completed": DONE,
    },
    "shipment_status": {"awaiting_collection": WAITING, "in_transit": MOVING, "delivered": DONE},
    "payment_status": {
        "succeeded": GOOD,
        "requires_payment_method": WAITING,
        "requires_action": WAITING,
        "processing": MOVING,
        "canceled": STOPPED,
    },
    "member_status": {"confirmed": GOOD, "pending": WAITING, "unsubscribed": PLAIN},
    "protocol_status": {"active": GOOD, "draft": WAITING, "retired": PLAIN},
    "drop_phase": {"upcoming": MOVING, "members": DONE, "open": GOOD, "closed": PLAIN},
    "legal_state": {"in_force": GOOD, "draft": WAITING, "retired": PLAIN},
    # Build E38: the sell flow and the photo service.
    "submission_status": {
        "draft": PLAIN,
        "checking": MOVING,
        "retake_needed": WAITING,
        "more_photos_needed": WAITING,
        "in_review": WAITING,
        "accepted": GOOD,
        "declined": STOPPED,
        "listed": DONE,
        "withdrawn": PLAIN,
    },
    "quality_status": {"pending": MOVING, "ok": GOOD, "retake": WAITING},
    "ml_run_status": {"queued": WAITING, "running": MOVING, "done": GOOD, "failed": STOPPED},
}


def badge(text: object, tone: str = PLAIN) -> SafeString:
    """A small coloured label, as unfold draws them."""
    html = render_to_string("unfold/helpers/label.html", {"text": text, "type": tone})
    return SafeString(html.strip())


def status_column(
    field: str, tones: Mapping[str, str], description: str
) -> Callable[[Any, Any], SafeString]:
    """A list column (or read-only field) showing ``field``'s choice as a badge."""

    @admin.display(description=description, ordering=field)
    def column(model_admin: Any, obj: Any) -> SafeString:
        value = getattr(obj, field)
        shown = getattr(obj, f"get_{field}_display")()
        return badge(shown, tones.get(value, PLAIN))

    return column


def thumbnail(url: str | None, alt: str, size: int = 48) -> SafeString:
    """A square photo, or a dashed empty square when there is none yet."""
    if not url:
        return format_html(
            '<span class="samwab-thumb samwab-thumb-empty" style="width:{0}px;height:{0}px" '
            'title="No photo yet"></span>',
            size,
        )
    return format_html(
        '<img class="samwab-thumb" src="{}" alt="{}" width="{}" height="{}" loading="lazy">',
        url,
        alt,
        size,
        size,
    )
