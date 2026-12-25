"""What the status page shows (build E69): whether the database and payments answer.

The answer is kept for ``STATUS_SECONDS`` (60) in the "local" cache (each process's own
memory, never the database cache of build E74), so visitors never wake the database more
than once a minute between them: Neon bills for the time it is awake.
Each server process keeps its own copy, so with two workers it is checked at most twice
a minute. A check that fails says "down"; it never raises.
"""

import logging
from typing import Any, Literal

from django.conf import settings
from django.core.cache import caches
from django.db import connection
from django.utils import timezone

logger = logging.getLogger(__name__)

State = Literal["working", "down", "not_set_up"]

CACHE_KEY = "site-status"


def current() -> dict[str, Any]:
    cache = caches["local"]
    found = cache.get(CACHE_KEY)
    if found is None:
        found = {"checked_at": timezone.now(), "database": _database(), "payments": _payments()}
        cache.set(CACHE_KEY, found, settings.STATUS_SECONDS)
    return dict(found)


def _database() -> State:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        logger.warning("The database did not answer the status check", exc_info=True)
        return "down"
    return "working"


def _payments() -> State:
    from apps.money.payments.providers import get_provider

    if settings.PAYMENT_PROVIDER == "stripe" and not settings.STRIPE_SECRET_KEY:
        return "not_set_up"
    try:
        return "working" if get_provider().is_reachable() else "down"
    except Exception:
        logger.warning("The payment check failed", exc_info=True)
        return "down"
