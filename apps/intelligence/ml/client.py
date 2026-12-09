"""Talking to the photo service (``SamwabLuxuryAI``): signed jobs out, signed results in.

Both directions carry ``X-Samwab-Signature: sha256=<hex HMAC-SHA256 of the raw
body>`` with one shared secret, ``ML_WEBHOOK_SECRET`` (env
``DJANGO_ML_WEBHOOK_SECRET``; the service keeps the same value). The service
answers a job at once with 202 and later posts the result to
``ML_CALLBACK_URL`` (env ``DJANGO_ML_CALLBACK_URL``), so no web request ever
waits on a model.

Tests replace ``transport`` with a fake; nothing here is reached in tests.
"""

import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.conf import settings

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-Samwab-Signature"
TIMEOUT_SECONDS = 10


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


def _post(url: str, body: bytes, headers: dict[str, str]) -> Answer:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            return Answer(response.status, _json(response.read()))
    except urllib.error.HTTPError as error:
        return Answer(error.code, _json(error.read()))


def _json(raw: bytes) -> dict[str, Any]:
    try:
        found = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


# Replaced in tests. Takes (url, body, headers) and returns an Answer, or raises OSError.
transport: Callable[[str, bytes, dict[str, str]], Answer] = _post


def send_job(payload: dict[str, Any]) -> Answer:
    """POST a job to ``{ML_SERVICE_URL}/v1/jobs``. Raises ``OSError`` if unreachable."""
    body = encode(payload)
    url = settings.ML_SERVICE_URL.rstrip("/") + "/v1/jobs"
    headers = {"Content-Type": "application/json", SIGNATURE_HEADER: sign(body)}
    return transport(url, body, headers)
