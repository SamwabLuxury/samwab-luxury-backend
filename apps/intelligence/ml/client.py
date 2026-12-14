"""Talking to the photo service (``SamwabLuxuryAI``): signed jobs out, signed results in.

Both directions carry ``X-Samwab-Signature: sha256=<hex HMAC-SHA256 of the raw
body>`` with one shared secret, ``ML_WEBHOOK_SECRET`` (env
``DJANGO_ML_WEBHOOK_SECRET``; the service keeps the same value). The service
answers a job at once with 202 and later posts the result to
``ML_CALLBACK_URL`` (env ``DJANGO_ML_CALLBACK_URL``), so no web request ever
waits on a model.

Live since 14 Dec 2026 on Google Cloud Run (build E51, the ML team's backend guide):
it sleeps when idle and takes about a minute to wake, so callers choose how long to
wait (a seller's own request briefly, the 5-minute job 90 s), and ``wake`` pings
``/health`` when a seller starts a bag so it is awake by her first photo.

Tests replace ``transport`` and ``pinger`` with fakes; nothing here is reached in tests.
"""

import hashlib
import hmac
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.conf import settings

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-Samwab-Signature"
# A cold start measured 55 to 65 s; the guide asks for at least 90 s.
LONG_TIMEOUT = 90
# Pinging /health only starts the service; nothing waits for the answer.
PING_TIMEOUT = 5
# At most one wake-up ping a minute from this process.
WAKE_EVERY_SECONDS = 60
_last_wake = 0.0
_wake_lock = threading.Lock()


@dataclass(frozen=True)
class Answer:
    status: int
    body: dict[str, Any]


def is_configured() -> bool:
    return bool(settings.ML_SERVICE_URL and settings.ML_WEBHOOK_SECRET)


def encode(payload: dict[str, Any]) -> bytes:
    """Compact JSON with sorted keys, as the service sends its own."""
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()


def sign(body: bytes, secret: str | None = None) -> str:
    key = (secret if secret is not None else settings.ML_WEBHOOK_SECRET).encode()
    return "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()


def signature_is_valid(body: bytes, header: str | None) -> bool:
    """Checked on the raw bytes, never on re-serialised JSON."""
    if not settings.ML_WEBHOOK_SECRET or not header:
        return False
    return hmac.compare_digest(sign(body), header.strip())


def _post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> Answer:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return Answer(response.status, _json(response.read()))
    except urllib.error.HTTPError as error:
        return Answer(error.code, _json(error.read()))


def _json(raw: bytes) -> dict[str, Any]:
    try:
        found = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _ping_in_background(url: str) -> None:
    def ping() -> None:
        try:
            with urllib.request.urlopen(url, timeout=PING_TIMEOUT):  # noqa: S310
                pass
        except OSError:
            pass  # the service is starting; that was the point

    threading.Thread(target=ping, daemon=True).start()


# Replaced in tests. ``transport`` takes (url, body, headers, timeout) and returns an
# Answer, or raises OSError; ``pinger`` takes the /health URL and returns at once.
transport: Callable[[str, bytes, dict[str, str], float], Answer] = _post
pinger: Callable[[str], None] = _ping_in_background


def _signed_post(path: str, payload: dict[str, Any], timeout: float) -> Answer:
    body = encode(payload)
    url = settings.ML_SERVICE_URL.rstrip("/") + path
    headers = {"Content-Type": "application/json", SIGNATURE_HEADER: sign(body)}
    return transport(url, body, headers, timeout)


def send_job(payload: dict[str, Any], *, timeout: float = LONG_TIMEOUT) -> Answer:
    """POST a job to ``{ML_SERVICE_URL}/v1/jobs``. Raises ``OSError`` if unreachable."""
    return _signed_post("/v1/jobs", payload, timeout)


def send_outcomes(outcomes: list[dict[str, Any]], *, timeout: float = LONG_TIMEOUT) -> Answer:
    """POST up to 500 outcomes to ``/v1/outcomes`` (answers ``{"stored": n}``)."""
    return _signed_post("/v1/outcomes", {"outcomes": outcomes}, timeout)


def wake() -> None:
    """Start the service if it sleeps (``GET /health``), at most once a minute. Never waits."""
    global _last_wake
    if not settings.ML_SERVICE_URL:
        return
    with _wake_lock:
        now = time.monotonic()
        if _last_wake and now - _last_wake < WAKE_EVERY_SECONDS:
            return
        _last_wake = now
    pinger(settings.ML_SERVICE_URL.rstrip("/") + "/health")


def forget_last_wake() -> None:
    """For tests: the next ``wake`` pings."""
    global _last_wake
    _last_wake = 0.0
