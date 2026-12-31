"""The photo service's 5-minute job (build E38): resend runs that got stuck."""

import time

from apps.intelligence.ml import client, services
from apps.platform.core.jobs import Counts


def resend_stuck_runs(until: float) -> Counts:
    """Send again any run the service has not accepted or answered in time.

    After ``MAX_ATTEMPTS`` sends a run fails, and its photos ask the seller to
    upload again. Resending is safe: the service answers ``already_running``
    for a run it is still working on.
    """
    counts: Counts = {"sent": 0, "unreachable": 0, "failed": 0, "left": 0}
    if not client.is_configured():
        return {"not_configured": 1}
    waiting = services.stuck_runs()
    if waiting:
        client.wake()  # build E77: a sleeping service is starting by the next run
    for index, (run_id, attempts) in enumerate(waiting):
        if time.monotonic() >= until:
            counts["left"] = len(waiting) - index
            break
        if attempts >= services.MAX_ATTEMPTS:
            services.fail(run_id, error="no_answer")
            counts["failed"] += 1
            continue
        outcome = services.send(run_id, timeout=services.job_timeout(until))
        if outcome == "sent":
            counts["sent"] += 1
        elif outcome == "refused":
            counts["failed"] += 1
        else:
            counts["unreachable"] += 1
    return counts


def send_outcomes(until: float) -> Counts:
    """Send what turned out to be true to the photo service (build E51)."""
    from apps.intelligence.ml import outcomes

    return outcomes.send_waiting(until)
