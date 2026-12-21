"""Her account's recent activity (build E35, Figma 07 "Recent activity").

Sign-ins, password changes and resets, two-step sign-in switched on or off, and
email changes are written to the audit log as they happen (allauth's signals, and
``email_change.confirm``), with the device that did it. ``recent_for`` reads them
back for her own "Recent activity" list. The audit log is append-only, so the list
is a true record; IP addresses are kept there for staff but never shown to her.
"""

from typing import Any

from django.dispatch import receiver
from django.http import HttpRequest

from apps.platform.audit import services as audit
from apps.platform.audit.models import AuditEvent
from apps.users.accounts.models import User

# The audit verbs shown to her, newest first, and how many.
VERBS = (
    "signed_in",
    "password_set",
    "password_changed",
    "password_reset",
    "two_step_on",
    "two_step_off",
    "recovery_codes_made",
    "email_changed",
)
LIMIT = 20
_PREFIX = f"{User._meta.label_lower}."


def _device(request: HttpRequest | None) -> str:
    if request is None:
        return ""
    return str(request.headers.get("User-Agent", ""))[:300]


def record(
    verb: str, user: User, request: HttpRequest | None, extra: dict[str, Any] | None = None
) -> None:
    changes = {"device": {"to": _device(request)}, **(extra or {})}
    audit.record(verb, user, by=user, changes=changes)


def recent_for(user: User) -> list[dict[str, Any]]:
    """Her last ``LIMIT`` account events: what happened, when, and on which device."""
    events = AuditEvent.objects.filter(
        object_type=User._meta.label_lower,
        object_id=user.pk,
        action__in=[_PREFIX + verb for verb in VERBS],
    ).order_by("-occurred_at")[:LIMIT]
    return [
        {
            "kind": event.action.removeprefix(_PREFIX),
            "at": event.occurred_at,
            "device": (event.changes.get("device") or {}).get("to", ""),
        }
        for event in events
    ]


# ---------- allauth's signals (connected in AccountsConfig.ready) ----------


def connect() -> None:
    from allauth.account import signals as account
    from allauth.mfa import signals as mfa

    @receiver(account.user_logged_in, weak=False, dispatch_uid="e35_signed_in")
    def _signed_in(request: HttpRequest, user: User, **_: Any) -> None:
        from apps.users.accounts import sign_in_alert

        new = sign_in_alert.check(user, request)  # build E56: before this sign-in is recorded
        # E61: a new device is marked, for the "Was this you?" banner on her security page.
        record("signed_in", user, request, {"new_device": {"to": True}} if new else None)

    @receiver(account.password_set, weak=False, dispatch_uid="e35_password_set")
    def _password_set(request: HttpRequest, user: User, **_: Any) -> None:
        record("password_set", user, request)

    @receiver(account.password_changed, weak=False, dispatch_uid="e35_password_changed")
    def _password_changed(request: HttpRequest, user: User, **_: Any) -> None:
        record("password_changed", user, request)

    @receiver(account.password_reset, weak=False, dispatch_uid="e35_password_reset")
    def _password_reset(request: HttpRequest, user: User, **_: Any) -> None:
        record("password_reset", user, request)

    @receiver(mfa.authenticator_added, weak=False, dispatch_uid="e35_authenticator_added")
    def _added(request: HttpRequest, user: User, authenticator: Any, **_: Any) -> None:
        kind = "recovery_codes_made" if authenticator.type == "recovery_codes" else "two_step_on"
        record(kind, user, request)

    @receiver(mfa.authenticator_removed, weak=False, dispatch_uid="e35_authenticator_removed")
    def _removed(request: HttpRequest, user: User, authenticator: Any, **_: Any) -> None:
        if authenticator.type != "recovery_codes":
            record("two_step_off", user, request)

    @receiver(mfa.authenticator_reset, weak=False, dispatch_uid="e35_authenticator_reset")
    def _reset(request: HttpRequest, user: User, authenticator: Any, **_: Any) -> None:
        if authenticator.type == "recovery_codes":
            record("recovery_codes_made", user, request)
