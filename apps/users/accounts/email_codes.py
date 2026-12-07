"""Verifying her email with a 6-digit code, at sign-up or later (build E26).

Why ours and not allauth's: the Figma sign-up lets her "Verify later", so she is
signed in before her email is verified (allauth's "optional" verification). allauth
sends codes only when verification is mandatory (its start-up check refuses the
mix), so allauth signs her up and in, and its adapter hook
(``AccountAdapter.send_confirmation_mail``) sends our code instead of its link.

The rules: 6 random digits (``secrets``); only a keyed hash is stored (HMAC-SHA256
with the secret key, the user's id mixed in, compared in constant time); 15 minutes
and 3 tries; a new code ends the older ones; a new code at most once a minute and 5
an hour. A verified email is recorded on allauth's own ``EmailAddress`` row, which
the rest of allauth (and checkout) reads.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from apps.users.accounts.exceptions import (
    CodeExpiredError,
    CodeTooSoonError,
    EmailAlreadyVerifiedError,
    IncorrectCodeError,
    TooManyCodesError,
)
from apps.users.accounts.models import EmailCode, User
from apps.users.accounts.selectors import has_verified_email

CODE_LIFETIME = timedelta(minutes=15)
MAX_TRIES = 3
RESEND_AFTER_SECONDS = 60
CODES_PER_HOUR = 5
TEMPLATE = "account/email/email_confirmation_signup"  # our own wording and look (E32a)


def digest(user: User, code: str) -> str:
    message = f"{user.pk}:{code}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def new_code(user: User, email: str) -> str:
    """Store a new code for ``email`` and end her older ones, within the sending limits."""
    now = timezone.now()
    latest = EmailCode.objects.filter(user=user).order_by("-created_at").first()
    if latest:
        waited = (now - latest.created_at).total_seconds()
        if waited < RESEND_AFTER_SECONDS:
            raise CodeTooSoonError(int(RESEND_AFTER_SECONDS - waited) or 1)
    if EmailCode.objects.filter(user=user, created_at__gte=now - timedelta(hours=1)).count() >= (
        CODES_PER_HOUR
    ):
        raise TooManyCodesError()
    code = f"{secrets.randbelow(10**6):06d}"
    with transaction.atomic():
        EmailCode.objects.filter(user=user, used_at__isnull=True).update(
            used_at=now, updated_at=now
        )
        EmailCode.objects.create(
            user=user,
            email=email,
            code_hash=digest(user, code),
            expires_at=now + CODE_LIFETIME,
        )
    return code


def send_mail(
    request: HttpRequest | None, template: str, to: str, context: dict[str, object]
) -> None:
    from allauth.account.adapter import get_adapter
    from allauth.core import context as allauth_context

    # allauth's mailer reads the request from its own context (set by its middleware
    # during a request); setting it here also covers calls from outside a request.
    with allauth_context.request_context(request):
        get_adapter(request).send_mail(template, to, context)


def send(user: User, request: HttpRequest) -> str:
    """Email her a new code and end any older one. Returns the code (for the caller's
    tests only; it is never shown or logged)."""
    if has_verified_email(user):
        raise EmailAlreadyVerifiedError()
    code = new_code(user, user.email)
    send_mail(request, TEMPLATE, user.email, {"code": code, "user": user})
    return code


def verify(user: User, code: str) -> None:
    """Check the code she typed; on success her email is verified.

    Already verified: nothing to do. The failed try is saved before the error is
    raised (an error inside the transaction would undo the count).
    """
    from allauth.account.models import EmailAddress

    if has_verified_email(user):
        return
    now = timezone.now()
    with transaction.atomic():
        current = (
            EmailCode.objects.select_for_update()
            .filter(user=user, used_at__isnull=True)
            .order_by("-created_at")
            .first()
        )
        # A code sent to a new address (an email change, E35) cannot verify this one.
        if current is not None and current.email != user.email:
            current = None
        if current is None or current.expires_at <= now or current.attempts >= MAX_TRIES:
            outcome = "expired"
        elif not hmac.compare_digest(current.code_hash, digest(user, code)):
            current.attempts += 1
            current.save(update_fields=["attempts", "updated_at"])
            outcome = "wrong"
        else:
            current.used_at = now
            current.save(update_fields=["used_at", "updated_at"])
            address, _ = EmailAddress.objects.get_or_create(
                user=user, email__iexact=user.email, defaults={"email": user.email}
            )
            address.verified = True
            address.primary = True
            address.save(update_fields=["verified", "primary"])
            outcome = "verified"
    if outcome == "expired":
        raise CodeExpiredError()
    if outcome == "wrong":
        raise IncorrectCodeError()
