"""Sell-flow emails (build E45), in the Figma email frame like the order emails.

The seller hears from us when the check ends (accepted with her price range or a
note that a specialist will set it, more photos needed, or declined), when a
specialist has set her range, and when her bag is live. Reviewers hear when a bag
lands in the review queue, so the 60-minute answer holds.

Each email is a ``SellEmail`` row written beside the change it tells about and sent
after that commits; a mail outage leaves it for the 5-minute job. The seller's emails
use the same words as her status screen and never carry a score, the model's
evidence, the past sales or a staff note.
"""

import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.inventory.submissions.models import SellEmail, SellEmailKind, SellSubmission
from apps.platform.core import emails as core_emails
from apps.platform.core.jobs import Counts

logger = logging.getLogger(__name__)
WAIT_BEFORE_RETRY_SECONDS = 60


def deliver(message: Any) -> None:
    """Hand the message to the mailer (Resend on the live site). Tests replace this."""
    message.send()


def queue(submission: SellSubmission, kind: str, key: str) -> None:
    """Write the email (once per kind and key) and send it after the commit."""
    row, made = SellEmail.objects.get_or_create(submission=submission, kind=kind, key=str(key)[:64])
    if made:
        transaction.on_commit(lambda: send(row.pk))


def reviewers() -> list[str]:
    """Active staff who may decide bags (the reviewer role, or the permission)."""
    from apps.users.accounts.models import User

    rule = Q(
        groups__permissions__codename="review_sellsubmission",
        groups__permissions__content_type__app_label="submissions",
    ) | Q(
        user_permissions__codename="review_sellsubmission",
        user_permissions__content_type__app_label="submissions",
    )
    found = User.objects.filter(rule, is_active=True, is_staff=True).distinct()
    # Sorted here, not by the database: PostgreSQL's order depends on its collation
    # (GitHub's sorts "reviewer@" before "reviewer-two@", a plain C collation the other
    # way), and the same list should come out the same everywhere.
    return sorted(set(found.values_list("email", flat=True)))


# ---------- what each email says ----------


def _money(value: Any) -> str:
    return str(value)


def _seller_context(submission: SellSubmission) -> dict[str, Any]:
    from apps.inventory.submissions.review import design_name

    return {
        "first_name": submission.seller.first_name,
        "name": design_name(submission),
        "button_url": settings.SELL_PAGE_URL.format(submission_id=submission.pk),
    }


def _decision(submission: SellSubmission, kind: str) -> tuple[str, str, dict[str, Any]]:
    from apps.inventory.submissions.review import outcome
    from apps.shop.pricing.services import seller_price

    said = outcome(submission) or {}
    context = {
        **_seller_context(submission),
        "kind": kind,
        "message": said.get("message", ""),
        "reasons": [reason["sentence"] for reason in said.get("reasons", [])],
        "eyebrow": "Your bag",
    }
    if kind == SellEmailKind.ACCEPTED:
        price = seller_price(submission)
        ready = price is not None and price["status"] == "ready"
        context.update(
            heading="Your bag passed our check.",
            preheader=f"Your {context['name']} passed our pre-check.",
            button_label="Set your price" if ready else "See your bag",
            price_ready=ready,
            # Build E55: where the range came from, in her screen's words (past sales,
            # eBay asking prices, our model or a specialist), never a fixed sentence.
            price_message=(price or {}).get("message", ""),
            rows=[
                {"label": "Suggested range", "value": f"{price['low']} – {price['high']}"},
                {"label": "Typical", "value": _money(price["typical"])},
            ]
            if ready and price
            else [],
        )
        subject = f"Your {context['name']} passed our check"
    elif kind == SellEmailKind.MORE_PHOTOS:
        context.update(
            heading="One more look, please.",
            preheader="We need a clearer photo to finish checking your bag.",
            button_label="Retake photos",
            rows=[],
        )
        subject = "We need another photo of your bag"
    else:
        context.update(
            heading="We can't accept this bag.",
            preheader="The result of our check on your bag.",
            button_label="See the details",
            rows=[],
        )
        subject = "The result of our check on your bag"
    return subject, "submissions/emails/decision", context


def _price_ready(submission: SellSubmission) -> tuple[str, str, dict[str, Any]]:
    from apps.shop.pricing.services import seller_price

    price = seller_price(submission) or {}
    context = {
        **_seller_context(submission),
        "eyebrow": "Your price",
        "heading": "Your price range is ready.",
        "preheader": "Our pricing specialist has set a range for your bag.",
        "message": price.get("message", ""),
        "button_label": "Set your price",
        "rows": [
            {"label": "Suggested range", "value": f"{price['low']} – {price['high']}"},
            {"label": "Typical", "value": _money(price["typical"])},
        ]
        if price.get("status") == "ready"
        else [],
    }
    return "Your price range is ready", "submissions/emails/price_ready", context


def _listed(submission: SellSubmission) -> tuple[str, str, dict[str, Any]]:
    from apps.shop.pricing.services import payout_preview

    listing = submission.listing
    piece = submission.piece
    rows = []
    if listing is not None:
        preview = payout_preview(listing.ask_minor)
        rows = [
            {"label": "Asking price", "value": _money(preview["price"])},
            {"label": "You receive when it sells", "value": _money(preview["you_receive"])},
        ]
    context = {
        **_seller_context(submission),
        "eyebrow": "Your bag",
        "heading": "Your bag is live.",
        "preheader": f"Your {piece.title if piece else 'bag'} is listed on Samwab.",
        "title": piece.title if piece else "",
        "hero_url": core_emails.photo_url(piece) if piece else "",
        "hero_alt": piece.title if piece else "",
        "button_url": settings.PIECE_PAGE_URL.format(listing_id=submission.listing_id),
        "button_label": "See your listing",
        "rows": rows,
    }
    return "Your bag is live on Samwab", "submissions/emails/listed", context


def _first_check(submission: SellSubmission, passed: bool) -> tuple[str, str, dict[str, Any]]:
    """LegitApp's verdict on her bag, authenticated before listing (build E55)."""
    context = _seller_context(submission)
    name = context["name"]
    listed = submission.authenticated_after_listing  # build E64: already on sale
    context.update(
        eyebrow="Authentication",
        passed=passed,
        listed=listed,
        reference=submission.first_check_reference,
        heading="LegitApp authenticated your bag." if passed else "Your bag didn’t pass.",
        preheader=f"Your {name} was authenticated by LegitApp."
        if passed
        else f"Your {name} didn’t pass LegitApp’s authentication.",
        button_label="See your bag" if listed or not passed else "List it",
        rows=[{"label": "LegitApp case", "value": submission.first_check_reference}],
    )
    subject = (
        f"Your {name} is authenticated by LegitApp"
        if passed
        else f"The result of LegitApp’s check on your {name}"
    )
    return subject, "submissions/emails/first_check", context


def _review_waiting(submission: SellSubmission) -> tuple[str, str, dict[str, Any]]:
    from apps.inventory.submissions.review import STAFF_REVIEW_MINUTES, design_name

    base = settings.ADMIN_SITE_URL.rstrip("/")
    context = {
        "eyebrow": "Review queue",
        "heading": "A bag is waiting for review.",
        "preheader": f"Please decide within {STAFF_REVIEW_MINUTES} minutes.",
        "name": design_name(submission),
        "minutes": STAFF_REVIEW_MINUTES,
        "button_url": f"{base}/submissions/bagtoreview/{submission.pk}/review/",
        "button_label": "Open the review",
        "rows": [
            {"label": "Bag", "value": design_name(submission)},
            {"label": "Seller", "value": submission.seller.email},
        ],
    }
    return f"Bag to review: {design_name(submission)}", "submissions/emails/review_waiting", context


BUILDERS: dict[str, Callable[[SellSubmission], tuple[str, str, dict[str, Any]]]] = {
    SellEmailKind.ACCEPTED: lambda s: _decision(s, SellEmailKind.ACCEPTED),
    SellEmailKind.MORE_PHOTOS: lambda s: _decision(s, SellEmailKind.MORE_PHOTOS),
    SellEmailKind.DECLINED: lambda s: _decision(s, SellEmailKind.DECLINED),
    SellEmailKind.PRICE_READY: _price_ready,
    SellEmailKind.LISTED: _listed,
    SellEmailKind.FIRST_CHECK_PASSED: lambda s: _first_check(s, True),
    SellEmailKind.FIRST_CHECK_FAILED: lambda s: _first_check(s, False),
    SellEmailKind.REVIEW_WAITING: _review_waiting,
}


def render(row: SellEmail) -> tuple[str, Any, list[str]]:
    """Subject, the ready message and its recipients."""
    submission = (
        SellSubmission.objects.select_related(
            "seller",
            "confirmed_product_model__brand",
            "claimed_product_model__brand",
            "piece",
            "listing",
        )
    ).get(pk=row.submission_id)
    subject, template, context = BUILDERS[row.kind](submission)
    to = reviewers() if row.kind == SellEmailKind.REVIEW_WAITING else [submission.seller.email]
    return subject, core_emails.compose(subject, template, context, to), to


def send(row_id: Any) -> bool:
    """Send one waiting email. True when this call sent it."""
    claimed = SellEmail.objects.filter(
        pk=row_id, sent_at__isnull=True, attempts__lt=SellEmail.MAX_ATTEMPTS
    ).update(attempts=F("attempts") + 1)
    if not claimed:
        return False
    row = SellEmail.objects.get(pk=row_id)
    try:
        _, message, to = render(row)
        if not to:
            SellEmail.objects.filter(pk=row_id).update(
                sent_at=timezone.now(), last_error="nobody to send to"
            )
            return False
        deliver(message)
    except Exception as error:  # a mail outage must never undo the change; it is logged
        logger.exception("sell email %s (%s): could not send", row_id, row.kind)
        SellEmail.objects.filter(pk=row_id).update(last_error=str(error)[:300])
        return False
    SellEmail.objects.filter(pk=row_id).update(sent_at=timezone.now(), sent_to=to, last_error="")
    return True


def send_waiting_sell_emails(until: float) -> Counts:
    """The 5-minute job: send emails a mail outage held back (oldest first)."""
    since = timezone.now() - timedelta(seconds=WAIT_BEFORE_RETRY_SECONDS)
    waiting = list(
        SellEmail.objects.filter(
            sent_at__isnull=True, attempts__lt=SellEmail.MAX_ATTEMPTS, created_at__lte=since
        )
        .order_by("created_at")
        .values_list("pk", flat=True)
    )
    counts: Counts = {"sent": 0, "failed": 0, "left": 0}
    for index, pk in enumerate(waiting):
        if time.monotonic() >= until:
            counts["left"] = len(waiting) - index
            break
        if send(pk):
            counts["sent"] += 1
        else:
            counts["failed"] += 1
    return counts
