"""Jobs that run every few minutes (build E30).

Render's free plan has no scheduler, so an uptime monitor calls a secret address
every 30 minutes (``api/views.JobsView``), and each call runs every job here once.

Each app registers its own jobs in ``AppConfig.ready`` with ``register``, so this
module never imports the apps that use it (the same idea as payments' listeners).
A job is a function that takes ``until`` (a ``time.monotonic()`` value: stop
starting new work after it) and returns counts of what it did, such as
``{"freed": 2, "left": 0}``. Every job must be safe to run twice, and safe to stop
part way: what it did not reach is done on the next call.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

Counts = dict[str, int]


@dataclass(frozen=True)
class Job:
    name: str
    run: Callable[[float], Counts]


_JOBS: list[Job] = []


def register(name: str, run: Callable[[float], Counts]) -> None:
    """Add a job, or replace the one with this name (keeping its place)."""
    for index, job in enumerate(_JOBS):
        if job.name == name:
            _JOBS[index] = Job(name, run)
            return
    _JOBS.append(Job(name, run))


def registered() -> list[Job]:
    return list(_JOBS)


def run_all(seconds: float, clock: Callable[[], float] = time.monotonic) -> list[dict[str, Any]]:
    """Run every job once, in order, within ``seconds``. A job that fails is logged
    and the others still run; jobs not reached in time wait for the next call."""
    until = clock() + seconds
    report: list[dict[str, Any]] = []
    for job in registered():
        if clock() >= until:
            report.append({"job": job.name, "status": "not_started", "counts": {}})
            continue
        try:
            counts = job.run(until)
        except Exception:
            logger.exception("job %s failed", job.name)
            report.append({"job": job.name, "status": "failed", "counts": {}})
            continue
        report.append({"job": job.name, "status": "done", "counts": dict(counts)})
    logger.info("jobs ran: %s", "; ".join(_summary(row) for row in report))
    return report


def _summary(row: dict[str, Any]) -> str:
    counts = " ".join(f"{key}={value}" for key, value in row["counts"].items())
    return f"{row['job']} {row['status']} {counts}".strip()
