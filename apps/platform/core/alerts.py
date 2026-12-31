"""Email someone when the backend hits an error (build E74, pre-launch check 12 Dec, item 1).

Before this, errors went only to Render's logs and nobody heard about them. Now every
record logged at ERROR or above (a crash in a request, ``logger.exception`` in a job or a
webhook) also emails ``ERROR_ALERT_EMAIL``, through the normal mailer (Resend on the live
site).

At most one email per kind of error per ``ERROR_ALERT_EVERY_SECONDS`` (an hour): a kind is
the logger, the exception's class and the line in our code where it happened. The count
lives in the shared cache, so two workers send one email between them; if the cache cannot
be reached (the database being down is itself a likely error), each process remembers on
its own instead.

No personal data, ever: no log message text (it can hold an email address), no exception
message, no address with its IDs or tokens, no request body. Only where it happened, the
kind of error, the address pattern (``/api/v1/orders/<id>/``) and the request ID, which
finds the full story in Render's logs.

Sending happens in the request that failed (once an hour per kind, so it costs little),
and an alert can never raise or loop: a failure to send is ignored, and anything logged
while sending is not alerted on.
"""

import hashlib
import logging
import threading
import time
import traceback
from datetime import UTC, datetime
from types import TracebackType

from django.conf import settings

# Loggers whose errors are noise from the internet, not faults of ours.
IGNORED_LOGGERS = ("django.security.DisallowedHost",)

_sending = threading.local()
_sent_here: dict[str, float] = {}  # used only when the shared cache cannot be reached
_sent_here_lock = threading.Lock()


def _our_frame(tb: TracebackType | None) -> str:
    """The last line of our own code in the traceback: "apps/shop/orders/services.py:120 in pay"."""
    found = ""
    for frame in traceback.extract_tb(tb):
        path = frame.filename.replace("\\", "/")
        for root in ("/apps/", "/configurations/"):
            if root in path:
                found = f"{root[1:]}{path.split(root, 1)[1]}:{frame.lineno} in {frame.name}"
    return found


def _route(record: logging.LogRecord) -> str:
    """The address pattern of the request, never the address itself (it holds IDs)."""
    request = getattr(record, "request", None)
    match = getattr(request, "resolver_match", None)
    route = getattr(match, "route", "") if match is not None else ""
    method = getattr(request, "method", "") or ""
    return f"{method} /{route}".strip() if route else (method or "")


def describe(record: logging.LogRecord) -> tuple[str, str, str]:
    """``(kind, subject, body)`` for a record: nothing personal in any of them."""
    error = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else ""
    where = _our_frame(record.exc_info[2]) if record.exc_info else ""
    if not where:
        where = f"{record.pathname.replace(chr(92), '/').rsplit('/apps/', 1)[-1]}:{record.lineno}"
    # The message's pattern ("job %s failed"), never its filled-in text.
    pattern = record.msg if isinstance(record.msg, str) else type(record.msg).__name__
    kind = hashlib.sha256(f"{record.name}|{error}|{where}".encode()).hexdigest()[:24]
    status = getattr(record, "status_code", "")
    subject = f"Samwab error: {error or record.levelname.title()} in {where}"[:200]
    lines = [
        "The Samwab backend logged an error.",
        "",
        f"When: {datetime.fromtimestamp(record.created, tz=UTC):%Y-%m-%d %H:%M:%S} UTC",
        f"Where: {where}",
        f"Error: {error or '(no exception)'}",
        f"Logger: {record.name} ({record.levelname})",
        f"Message pattern: {pattern[:200]}",
        f"Request: {_route(record) or '(not in a request)'}"
        + (f", answered {status}" if status else ""),
        f"Request ID: {getattr(record, 'request_id', None) or '(none)'}",
        "",
        "Search Render's logs for the request ID to see the full error.",
        f"You get at most one email an hour for this kind of error "
        f"(ERROR_ALERT_EVERY_SECONDS = {settings.ERROR_ALERT_EVERY_SECONDS}).",
    ]
    return kind, subject, "\n".join(lines)


def _first_this_hour(kind: str) -> bool:
    """True once per kind per period, across workers when the shared cache answers."""
    seconds = settings.ERROR_ALERT_EVERY_SECONDS
    try:
        from django.core.cache import cache

        return bool(cache.add(f"error-alert:{kind}", 1, seconds))
    except Exception:
        now = time.monotonic()
        with _sent_here_lock:
            last = _sent_here.get(kind)
            if last is not None and now - last < seconds:
                return False
            _sent_here[kind] = now
            return True


class ErrorAlertHandler(logging.Handler):
    """A logging handler (base.py ``LOGGING``): emails each new kind of error."""

    def emit(self, record: logging.LogRecord) -> None:
        to = getattr(settings, "ERROR_ALERT_EMAIL", "")
        if not to or getattr(_sending, "busy", False) or record.name in IGNORED_LOGGERS:
            return
        _sending.busy = True
        try:
            kind, subject, body = describe(record)
            if not _first_this_hour(kind):
                return
            from django.core.mail import send_mail

            send_mail(subject, body, None, [to])
        except Exception:  # noqa: S110 (an alert must never break the request or loop)
            pass
        finally:
            _sending.busy = False
