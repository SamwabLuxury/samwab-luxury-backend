"""Feeding the truth back to the photo service (build E51; the ML team's guide,
section 7): it is how her models improve.

An outcome is saved with the change that makes it known (her confirmed design,
a staff decision) and sent by the 5-minute job ``send_ml_outcomes``, up to 500 a
call. While the service is away they wait; a refusal (4xx) is kept with its error
and never resent. LegitApp and Entrupy verdicts come from staff recording a sold bag's
check on its piece (build E53); buyer-dispute outcomes come with that build.
"""

import logging
import time
from typing import Any

from django.db.models import F
from django.utils import timezone

from apps.intelligence.ml import client, services
from apps.intelligence.ml.enums import Authenticity, OutcomeSource, RunStatus, RunStep
from apps.intelligence.ml.models import MlOutcome, MlRun
from apps.inventory.catalog import ml_slugs
from apps.inventory.catalog.models import ProductModel
from apps.inventory.submissions.models import SellSubmission
from apps.platform.core.jobs import Counts

logger = logging.getLogger(__name__)

BATCH = 500
# A refused outcome is marked with this many attempts, so it is never picked again.
GIVE_UP = 99


def _latest(submission: SellSubmission, step: str) -> MlRun | None:
    return (
        MlRun.objects.filter(submission=submission, step=step, status=RunStatus.DONE)
        .order_by("-finished_at")
        .first()
    )


def seller_confirmed(submission: SellSubmission, design: ProductModel) -> MlOutcome | None:
    """She confirmed (or chose) her bag's design: the truth for the identify run."""
    run = _latest(submission, RunStep.IDENTIFY)
    if run is None:
        return None
    return MlOutcome.objects.create(
        run=run,
        step=RunStep.IDENTIFY,
        source=OutcomeSource.SELLER_CONFIRMED,
        brand=ml_slugs.theirs(design.brand) or "",
        model=design.slug,
    )


def seller_named(submission: SellSubmission) -> MlOutcome | None:
    """Build E71: her model isn't in the list, so she typed it: the truth for the identify
    run is her brand, with no model of ours. What she typed goes in the note."""
    run = _latest(submission, RunStep.IDENTIFY)
    if run is None or submission.confirmed_brand is None:
        return None
    return MlOutcome.objects.create(
        run=run,
        step=RunStep.IDENTIFY,
        source=OutcomeSource.SELLER_CONFIRMED,
        brand=ml_slugs.theirs(submission.confirmed_brand) or "",
        model="",
        note=f"Not in the list; she typed: {submission.typed_model_name}"[:500],
    )


def _brand_and_model(submission: SellSubmission) -> tuple[str, str]:
    """What we know for the originality truth: her confirmed design, else her brand alone."""
    design = submission.confirmed_product_model
    if design is not None:
        return ml_slugs.theirs(design.brand) or "", design.slug
    return ml_slugs.theirs(submission.confirmed_brand) or "", ""


def staff_decided(submission: SellSubmission, *, accepted: bool) -> MlOutcome | None:
    """Staff accepted or declined at review: the truth for the originality run.

    The staff note is never sent (it may name people).
    """
    run = _latest(submission, RunStep.ORIGINALITY)
    if run is None:
        return None
    brand, model = _brand_and_model(submission)
    return MlOutcome.objects.create(
        run=run,
        step=RunStep.ORIGINALITY,
        source=OutcomeSource.STAFF,
        brand=brand,
        model=model,
        authenticity=Authenticity.AUTHENTIC if accepted else Authenticity.NOT_AUTHENTIC,
    )


# The services whose verdicts the photo service learns from, by how staff write them
# in the piece's "checked with" field (build E53).
_PROVIDERS = {"legitapp": OutcomeSource.LEGITAPP, "entrupy": OutcomeSource.ENTRUPY}


def provider_verdict(piece: Any, *, authentic: bool) -> MlOutcome | None:
    """Staff recorded LegitApp's or Entrupy's verdict on a bag that came through the sell
    flow (build E53): the truth for its originality run.

    Only for pieces made from a sell submission and checked with one of the two
    services (the piece's ``checked_with``); a Samwab-only check sends nothing (staff
    decisions are already sent at review). The note is the service and its reference."""
    source = _PROVIDERS.get("".join(str(piece.checked_with or "").lower().split()))
    if source is None:
        return None
    submission = (
        SellSubmission.objects.filter(piece=piece)
        .select_related("confirmed_product_model__brand", "confirmed_brand")
        .first()
    )
    if submission is None:
        return None
    note = f"{piece.checked_with} {piece.check_reference}".strip()
    return _verdict(submission, source=source, authentic=authentic, note=note)


def first_check_verdict(
    submission: SellSubmission, *, authentic: bool, reference: str
) -> MlOutcome | None:
    """LegitApp's verdict on a bag authenticated before it was listed (build E55)."""
    return _verdict(
        submission,
        source=OutcomeSource.LEGITAPP,
        authentic=authentic,
        note=f"LegitApp {reference}".strip(),
    )


def _verdict(
    submission: SellSubmission, *, source: str, authentic: bool, note: str
) -> MlOutcome | None:
    run = _latest(submission, RunStep.ORIGINALITY)
    if run is None:
        return None
    brand, model = _brand_and_model(submission)
    return MlOutcome.objects.create(
        run=run,
        step=RunStep.ORIGINALITY,
        source=source,
        brand=brand,
        model=model,
        authenticity=Authenticity.AUTHENTIC if authentic else Authenticity.NOT_AUTHENTIC,
        note=note[:500],
    )


def send_waiting(until: float) -> Counts:
    """The 5-minute job: send waiting outcomes in batches."""
    counts: Counts = {"sent": 0, "failed": 0, "left": 0}
    if not client.is_configured():
        return {"not_configured": 1}
    if MlOutcome.objects.filter(sent_at__isnull=True, attempts__lt=GIVE_UP).exists():
        client.wake()  # build E77: a sleeping service is starting by the next run
    while True:
        waiting = list(
            MlOutcome.objects.filter(sent_at__isnull=True, attempts__lt=GIVE_UP)
            .select_related("run")
            .order_by("created_at")[:BATCH]
        )
        if not waiting:
            return counts
        if time.monotonic() >= until:
            counts["left"] += len(waiting)
            return counts
        ids = [outcome.pk for outcome in waiting]
        try:
            answer = client.send_outcomes(
                [outcome.as_payload() for outcome in waiting], timeout=services.job_timeout(until)
            )
        except OSError:
            logger.warning("photo service unreachable for %s outcomes", len(waiting))
            MlOutcome.objects.filter(pk__in=ids).update(attempts=_plus_one())
            counts["left"] += len(waiting)
            return counts
        if 200 <= answer.status < 300:
            MlOutcome.objects.filter(pk__in=ids).update(
                sent_at=timezone.now(), attempts=_plus_one(), error="", updated_at=timezone.now()
            )
            counts["sent"] += len(waiting)
            continue
        if 400 <= answer.status < 500:
            MlOutcome.objects.filter(pk__in=ids).update(
                attempts=GIVE_UP,
                error=f"refused {answer.status}: {services.short(answer.body)}"[:300],
                updated_at=timezone.now(),
            )
            counts["failed"] += len(waiting)
            continue
        logger.warning("photo service answered %s for outcomes", answer.status)
        MlOutcome.objects.filter(pk__in=ids).update(attempts=_plus_one())
        counts["left"] += len(waiting)
        return counts


def _plus_one() -> F:
    return F("attempts") + 1  # type: ignore[return-value]
