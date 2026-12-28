"""Keep Gunicorn's workers inside the live server's memory (build E63).

The live server has 512 MB for the main process and two workers. Python and Pillow
keep memory a request has freed instead of giving it back to the server, so a
worker that once handled a photo stayed about 100 MB larger, and the next photo
pushed the server over its limit (out-of-memory restarts on 14, 15 and 18 Dec).

After each request a worker that has grown past ``TRIM_ABOVE_MB`` gives freed memory
back (glibc's ``malloc_trim``). If it is still past ``RESTART_ABOVE_MB``, it finishes
that request and Gunicorn starts a fresh one in its place: nothing is cut off.
``gunicorn.conf.py`` (at the project root, read by Gunicorn by itself) uses this.
"""

import contextlib
import ctypes
import ctypes.util
import logging
import mmap
import os
from typing import Any, Protocol

logger = logging.getLogger(__name__)

# A worker uses about 90 MB at rest; two at RESTART_ABOVE_MB plus the main process fit in 512 MB.
TRIM_ABOVE_MB = int(os.environ.get("GUNICORN_TRIM_ABOVE_MB", "130"))
RESTART_ABOVE_MB = int(os.environ.get("GUNICORN_RESTART_ABOVE_MB", "200"))


class Worker(Protocol):
    alive: bool
    pid: int


def _load_libc() -> Any:
    name = ctypes.util.find_library("c")
    if not name:
        return None
    try:
        libc = ctypes.CDLL(name)
        libc.malloc_trim  # noqa: B018  (only glibc has it: Linux, as on Render)
    except (OSError, AttributeError):
        return None
    return libc


_libc = _load_libc()


def memory_mb() -> int:
    """This process's resident memory, in MB (0 where /proc doesn't exist, as on macOS)."""
    try:
        with open("/proc/self/statm") as statm:
            pages = int(statm.read().split()[1])
    except (OSError, ValueError, IndexError):
        return 0
    return pages * mmap.PAGESIZE // (1024 * 1024)


def give_back_memory() -> None:
    if _libc is not None:
        _libc.malloc_trim(0)


def after_request(worker: Worker) -> None:
    """Gunicorn's ``post_request`` hook."""
    if memory_mb() <= TRIM_ABOVE_MB:
        return
    give_back_memory()
    held = memory_mb()
    if held > RESTART_ABOVE_MB:
        logger.warning(
            "Worker %s holds %s MB after a request (limit %s MB): restarting it.",
            worker.pid,
            held,
            RESTART_ABOVE_MB,
        )
        worker.alive = False  # Gunicorn replaces it once this request is answered


def worker_timed_out(worker: Worker) -> None:
    """Gunicorn's ``worker_abort`` hook (build E77): a request ran past the 30-second limit.

    Gunicorn's own "WORKER TIMEOUT" line never reaches Django's logging, so the error
    email (E74) didn't hear of it. This logs it as an error through Django's logging,
    which emails the alert address once an hour. No address, query or body: the jobs
    address carries a key.
    """
    # The worker is going away; never fail here.
    with contextlib.suppress(Exception):
        logger.error(
            "Worker %s was stopped: a request ran past the server's time limit.", worker.pid
        )
