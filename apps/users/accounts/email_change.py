"""Changing her sign-in email (build E35, Figma 06 "Edit profile").

"A new email needs a 6-digit code before we use it": the code goes to the **new**
address, so only someone who can read it can move the account there. Until she
types it, nothing changes and she keeps signing in with the old address. When she
does, the new address becomes her only (and verified) email, the change is
recorded in the audit log, and the old address gets a notice, so a stolen session
cannot quietly take the account.

The codes are the same as for verifying (``email_codes``): 6 digits, hashed, 15
minutes, 3 tries, one a minute and 5 an hour, and a new code ends older ones.
"""

import hmac

from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from apps.platform.audit import services as audit
from apps.users.accounts import email_codes
from apps.users.accounts.exceptions import (
    CodeExpiredError,
    EmailTakenError,
    IncorrectCodeError,
    SameEmailError,
)
from apps.users.accounts.managers import normalise_email
from apps.users.accounts.models import EmailCode, User

CODE_TEMPLATE = "account/email/email_change_code"
NOTICE_TEMPLATE = "account/email/email_changed_notice"


def _taken(email: str, user: User) -> bool:
    return User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists()


def start(user: User, new_email: str, request: HttpRequest) -> str:
    """Email a code to ``new_email``. Returns the code (tests only; never shown or logged)."""
    email = normalise_email(new_email)
    if email == user.email:
        raise SameEmailError()
    if _taken(email, user):
        raise EmailTakenError()
    code = email_codes.new_code(user, email)
    email_codes.send_mail(request, CODE_TEMPLATE, email, {"code": code, "user": user})
    return code


def confirm(user: User, code: str, request: HttpRequest | None) -> User:
    """Check the code sent to the new address; on success the account moves there.

    A failed try is saved before the error is raised, as in ``email_codes.verify``.
    """
    from allauth.account.models import EmailAddress

    now = timezone.now()
    with transaction.atomic():
        current = (
            EmailCode.objects.select_for_update()
            .filter(user=user, used_at__isnull=True)
            .exclude(email=user.email)
            .order_by("-created_at")
            .first()
        )
        if (
            current is None
            or current.expires_at <= now
            or current.attempts >= email_codes.MAX_TRIES
        ):
            outcome = "expired"
        elif not hmac.compare_digest(current.code_hash, email_codes.digest(user, code)):
            current.attempts += 1
            current.save(update_fields=["attempts", "updated_at"])
            outcome = "wrong"
        elif _taken(current.email, user):
            outcome = "taken"
        else:
            current.used_at = now
            current.save(update_fields=["used_at", "updated_at"])
            old = user.email
            user.email = current.email
            user.save(update_fields=["email", "updated_at"])
            EmailAddress.objects.filter(user=user).delete()
            EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
            audit.record(
                "email_changed", user, by=user, changes={"email": {"from": old, "to": user.email}}
            )
            transaction.on_commit(
                lambda: email_codes.send_mail(
                    request, NOTICE_TEMPLATE, old, {"user": user, "new_email": user.email}
                )
            )
            outcome = "changed"
    if outcome == "expired":
        raise CodeExpiredError()
    if outcome == "wrong":
        raise IncorrectCodeError()
    if outcome == "taken":
        raise EmailTakenError()
    return user
