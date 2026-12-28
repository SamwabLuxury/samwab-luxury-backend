"""Sending jobs to the photo service and taking in its results (ML contract; build E38).

A job is saved first (``queued``) and sent once the saving transaction commits,
so a job never refers to a photo that was rolled back. The service answers 202
(``accepted``, or ``already_running`` for a run it already has: resending is
safe), so the run becomes ``running``. Its result arrives at the signed webhook
and ends the run (``done`` or ``failed``). Runs that get stuck are resent by
``jobs.resend_stuck_runs``.

What a result means for the seller's photos is the submissions app's business:
``receive_result`` hands each finished run to ``submissions.services.on_run_finished``.
"""

import json
import logging
import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.intelligence.ml import client
from apps.intelligence.ml.enums import FINISHED, RunStatus, RunStep
from apps.intelligence.ml.exceptions import (
    MlResultNotUnderstoodError,
    MlRunUnknownError,
    MlSignatureInvalidError,
)
from apps.intelligence.ml.models import MlModelVersion, MlRun
from apps.inventory.submissions.models import SellSubmission

logger = logging.getLogger(__name__)

# A run is sent again if the service has not accepted it after this long, or has
# not answered within RUNNING_TIMEOUT (the guide: 5 minutes after a 202, same
# run_id); after MAX_ATTEMPTS sends it fails.
RESEND_AFTER = timedelta(minutes=2)
RUNNING_TIMEOUT = timedelta(minutes=5)
# How long a send waits for the service's 202. Inside a seller's own request
# briefly, so a sleeping service (about a minute to wake) never holds her upload;
# the 5-minute job waits the guide's 90 s.
IN_REQUEST_TIMEOUT = 10
JOB_TIMEOUT = client.LONG_TIMEOUT
# Build E77: the jobs run inside one web request, which the live server ends at 30 s
# (it killed two workers on 27 Dec waiting 90 s for a sleeping service). A send from a
# job waits at most until the jobs' own stop time plus this, never the full 90 s; a
# service that is still waking is tried again on the next run.
JOB_GRACE_SECONDS = 6.0


def job_timeout(until: float, clock: Callable[[], float] = time.monotonic) -> float:
    """How long a send from a job may wait: up to ``until`` plus the grace, at most 90 s."""
    return max(1.0, min(float(JOB_TIMEOUT), until + JOB_GRACE_SECONDS - clock()))


MAX_ATTEMPTS = 5
# The service refuses jobs with more photos than this (too_many_images).
MAX_IMAGES = 40


def start_run(
    submission: SellSubmission,
    step: str,
    *,
    images: list[dict[str, Any]],
    context: dict[str, Any],
) -> MlRun:
    """Save a job and send it once the current transaction commits."""
    if len(images) > MAX_IMAGES:
        raise ValueError(f"A job takes at most {MAX_IMAGES} photos.")
    run = MlRun(submission=submission, step=step)
    run.request = {
        "run_id": str(run.pk),
        "step": step,
        "images": images,
        "context": context,
        "callback_url": settings.ML_CALLBACK_URL,
    }
    run.save()
    transaction.on_commit(lambda: send(run.pk), robust=True)
    return run


def send(run_id: Any, *, timeout: float = IN_REQUEST_TIMEOUT) -> str:
    """Send (or resend) a run. Returns what happened, for the job counts.

    Never raises for the service being away: the run stays queued and is resent.
    """
    if not client.is_configured():
        return "not_configured"
    with transaction.atomic():
        run = MlRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None or run.status in FINISHED:
            return "skipped"
        run.attempts += 1
        run.last_sent_at = timezone.now()
        run.save(update_fields=["attempts", "last_sent_at", "updated_at"])
        payload = run.request
    try:
        answer = client.send_job(payload, timeout=timeout)
    except OSError:
        logger.warning("photo service unreachable for run %s", run_id)
        return "unreachable"
    if answer.status == 202:
        MlRun.objects.filter(pk=run_id, status=RunStatus.QUEUED).update(
            status=RunStatus.RUNNING, updated_at=timezone.now()
        )
        return "sent"
    if answer.status == 422:
        # A body the service will never take: resending cannot help.
        fail(run_id, error=f"refused: {short(answer.body)}")
        return "refused"
    logger.warning("photo service answered %s for run %s", answer.status, run_id)
    return "unreachable"


def short(body: dict[str, Any]) -> str:
    return json.dumps(body, sort_keys=True)[:250]


def receive_result(raw_body: bytes, signature: str | None) -> MlRun:
    """Take in one result from the webhook. Repeats of a finished run change nothing."""
    if not client.signature_is_valid(raw_body, signature):
        raise MlSignatureInvalidError()
    try:
        result = json.loads(raw_body, parse_constant=_no_constants)
        run_id = result["run_id"]
        status = result["status"]
    except (ValueError, KeyError, TypeError) as error:
        raise MlResultNotUnderstoodError() from error
    if status not in (RunStatus.DONE, RunStatus.FAILED):
        raise MlResultNotUnderstoodError()

    with transaction.atomic():
        known = _uuid_or_none(run_id)
        run = None if known is None else MlRun.objects.select_for_update().filter(pk=known).first()
        if run is None:
            raise MlRunUnknownError()
        if run.status in FINISHED:
            return run  # a retry of a result already taken in
        run.status = status
        run.response = result
        run.error = str(result.get("error") or "")[:300]
        run.model_versions = result.get("model_versions") or {}
        run.finished_at = timezone.now()
        run.save()
        _note_versions(run.model_versions)
        _hand_over(run)
    return run


def _no_constants(name: str) -> Any:
    """JSON has no NaN or Infinity; refuse them rather than store something invalid."""
    raise ValueError(f"{name} is not JSON")


def fail(run_id: Any, *, error: str) -> None:
    """End a run that will never get a result (refused, or no answer after every try)."""
    with transaction.atomic():
        run = MlRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None or run.status in FINISHED:
            return
        run.status = RunStatus.FAILED
        run.error = error[:300]
        run.finished_at = timezone.now()
        run.save()
        _hand_over(run)


def _hand_over(run: MlRun) -> None:
    from apps.inventory.submissions import services as submissions

    submissions.on_run_finished(run)


def _note_versions(versions: Any) -> None:
    """Keep every model version that answered, as ``shadow`` until staff say otherwise."""
    if not isinstance(versions, dict):
        return
    for component, version in versions.items():
        if isinstance(component, str) and isinstance(version, str) and version:
            MlModelVersion.objects.get_or_create(component=component[:40], version=version[:80])


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def stuck_runs() -> list[Any]:
    """Runs to send again: queued and not tried lately, or running with no answer."""
    now = timezone.now()
    not_tried_lately = Q(last_sent_at__isnull=True) | Q(last_sent_at__lte=now - RESEND_AFTER)
    waiting = (Q(status=RunStatus.QUEUED) & not_tried_lately) | Q(
        status=RunStatus.RUNNING, last_sent_at__lte=now - RUNNING_TIMEOUT
    )
    return list(
        MlRun.objects.filter(waiting).order_by("queued_at").values_list("pk", "attempts")[:200]
    )


def latest_done(submission: SellSubmission, step: str) -> MlRun | None:
    return (
        MlRun.objects.filter(submission=submission, step=step, status=RunStatus.DONE)
        .order_by("-finished_at")
        .first()
    )


def latest_finished(submission: SellSubmission, step: str) -> MlRun | None:
    """The newest run of ``step`` that has an answer, done or failed."""
    return (
        MlRun.objects.filter(submission=submission, step=step, status__in=FINISHED)
        .order_by("-finished_at")
        .first()
    )


__all__ = [
    "RunStep",
    "fail",
    "latest_done",
    "latest_finished",
    "receive_result",
    "send",
    "start_run",
    "stuck_runs",
]
