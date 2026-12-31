"""Gunicorn settings, read by Gunicorn from the folder it starts in (build E63).

The number of workers still comes from ``WEB_CONCURRENCY`` (Render: 2). The memory
rules are in ``configurations/gunicorn_hooks.py``.
"""

from typing import Any

from configurations.gunicorn_hooks import after_request, worker_timed_out

# A safety net as well: each worker is replaced after about a thousand requests
# (Render's health check alone makes one every 5 seconds per server).
max_requests = 1000
max_requests_jitter = 100


def post_request(worker: Any, req: Any, environ: Any, resp: Any) -> None:
    after_request(worker)


def worker_abort(worker: Any) -> None:
    worker_timed_out(worker)  # build E77
