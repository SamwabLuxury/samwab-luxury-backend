"""An email when her account signs in on a device it hasn't used before (build E56).

Being signed in on a phone and a laptop at once is normal (sellers shoot on the phone and
price on the laptop). What protects the account is hearing about a new one: "New sign-in to
your Samwab account", with the device and the time, and a button to Sign-in and security,
where she can see where she's signed in and sign the others out (build E35).

A device is its browser and system ("Safari on iPhone"), read from the User-Agent, so a
browser update doesn't count as new. Her first sign-in (joining) sends nothing; nor does a
device she has signed in with in the last ``REMEMBER``. Never an IP address: those stay in
the audit log for staff.
"""

import re
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from apps.platform.audit.models import AuditEvent
from apps.users.accounts import email_codes
from apps.users.accounts.models import User

TEMPLATE = "account/email/new_sign_in"
# How far back a device still counts as known.
REMEMBER = timedelta(days=180)
_SIGNED_IN = f"{User._meta.label_lower}.signed_in"

# Most specific first: Edge, Opera and Samsung say "Chrome" too, Chrome says "Safari".
_BROWSERS = (
    (r"Edg(e|A|iOS)?/", "Edge"),
    (r"OPR/|Opera", "Opera"),
    (r"SamsungBrowser/", "Samsung Internet"),
    (r"CriOS/", "Chrome"),
    (r"FxiOS/|Firefox/", "Firefox"),
    (r"Chrome/|Chromium/", "Chrome"),
    (r"Safari/", "Safari"),
)
_SYSTEMS = (
    (r"iPhone", "iPhone"),
    (r"iPad", "iPad"),
    (r"Android", "Android"),
    (r"CrOS", "ChromeOS"),
    (r"Windows", "Windows"),
    (r"Macintosh|Mac OS X", "Mac"),
    (r"Linux", "Linux"),
)


def device_name(user_agent: str) -> str:
    """ "Safari on iPhone", "Chrome on Windows"; "an unknown browser" when we can't tell."""
    browser = next((name for pattern, name in _BROWSERS if re.search(pattern, user_agent)), None)
    system = next((name for pattern, name in _SYSTEMS if re.search(pattern, user_agent)), None)
    if browser and system:
        return f"{browser} on {system}"
    if browser or system:
        return f"{browser or 'A browser'}{f' on {system}' if system else ''}"
    return "An unknown browser"


def _known(user: User) -> list[str] | None:
    """The devices of her earlier sign-ins (recent ones); None if she has never signed in."""
    events = AuditEvent.objects.filter(
        object_type=User._meta.label_lower, object_id=user.pk, action=_SIGNED_IN
    )
    if not events.exists():
        return None
    recent = events.filter(occurred_at__gte=timezone.now() - REMEMBER)
    return [device_name((event.changes.get("device") or {}).get("to", "")) for event in recent]


def check(user: User, request: HttpRequest | None) -> bool:
    """Called as she signs in, before the sign-in is recorded: emails her if this device is
    new to her account. Returns whether an email was queued."""
    if not settings.SIGN_IN_ALERTS or request is None or not user.email:
        return False
    known = _known(user)
    if known is None:  # her first sign-in: joining, or the first since this was built
        return False
    device = device_name(str(request.headers.get("User-Agent", "")))
    if device in known:
        return False
    at = timezone.localtime(timezone.now(), ZoneInfo(settings.VAULT_TIMEZONE))
    context = {
        "user": user,
        "device": device,
        "when": f"{at.day} {at:%b %Y, %H:%M} Chicago time",
        "button_url": f"{settings.FRONTEND_URL.rstrip('/')}/my-vault/profile/security",
        "button_label": "Check where you’re signed in",
    }
    transaction.on_commit(lambda: email_codes.send_mail(request, TEMPLATE, user.email, context))
    return True


# ---------- "Was this you?" on her security page (build E61) ----------

ASK_FOR = timedelta(days=7)
CONFIRMED = "new_sign_in_confirmed"


def pending(user: User) -> dict[str, Any] | None:
    """Her latest sign-in from a new device in the last 7 days that she hasn't said was her:
    ``{"device": "Safari on iPhone", "at": datetime}``, or None."""
    events = AuditEvent.objects.filter(object_type=User._meta.label_lower, object_id=user.pk)
    since = timezone.now() - ASK_FOR
    confirmed = (
        events.filter(action=f"{User._meta.label_lower}.{CONFIRMED}")
        .order_by("-occurred_at")
        .values_list("occurred_at", flat=True)
        .first()
    )
    if confirmed is not None:
        since = max(since, confirmed)
    for event in events.filter(
        action=f"{User._meta.label_lower}.signed_in", occurred_at__gt=since
    ).order_by("-occurred_at"):
        if (event.changes.get("new_device") or {}).get("to") is True:
            agent = (event.changes.get("device") or {}).get("to", "")
            return {"device": device_name(agent), "at": event.occurred_at}
    return None


def confirm(user: User, request: HttpRequest | None) -> None:
    """She says it was her: the banner goes until the next new device."""
    from apps.users.accounts import activity

    activity.record(CONFIRMED, user, request)
