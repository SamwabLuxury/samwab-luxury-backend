"""Sellers' ID check with Stripe Identity: S1.3 "Confirm it's you" (build E59).

She photographs her ID and takes a selfie on Stripe's own page; Stripe matches them and
tells us only the outcome. Whenever she looks (``current``), a check that isn't finished
is read again from Stripe, so a missed webhook never leaves her stuck.
"""

import logging
from dataclasses import dataclass

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.money.payments.exceptions import (
    IdentityAlreadyVerifiedError,
    IdentityNotVerifiedError,
    PaymentProviderError,
)
from apps.money.payments.models import IdentityCheck
from apps.money.payments.payout_setup import back_to
from apps.money.payments.providers import get_provider
from apps.platform.core.ids import new_uuid
from apps.users.accounts.models import User

logger = logging.getLogger(__name__)

NOT_STARTED = "not_started"
PROCESSING = "processing"
VERIFIED = "verified"
TRY_AGAIN = "try_again"

# What she reads when Stripe refuses: what to do differently, never a score.
PROBLEMS = {
    "consent_declined": "You didn't agree to the check. Start again and agree to continue.",
    "document_expired": "That ID has expired. Please use one that is still valid.",
    "document_type_not_supported": "We can't use that kind of ID. Use a driver's license, "
    "passport or state ID card.",
    "document_unverified_other": "Stripe couldn't read your ID. Try again in good light, "
    "with the whole ID in the photo.",
    "selfie_document_missing_photo": "Your ID needs a photo of you on it.",
    "selfie_face_mismatch": "Your selfie didn't match the photo on your ID. Try again, facing "
    "the camera in good light.",
    "selfie_unverified_other": "Stripe couldn't check your selfie. Try again in good light.",
    "selfie_manipulated": "Stripe couldn't check your selfie. Try again in good light.",
    "under_supported_age": "You need to be 18 or over to sell on Samwab.",
    "country_not_supported": "We can only accept ID from the countries Stripe supports.",
}
GENERAL_PROBLEM = "Stripe couldn't confirm it's you. Please try again."


@dataclass(frozen=True)
class IdentityState:
    """S1.3's state: ``not_started``, ``processing``, ``verified`` or ``try_again``."""

    state: str
    problem: str = ""

    @property
    def verified(self) -> bool:
        return self.state == VERIFIED


def state_of(check: IdentityCheck | None) -> IdentityState:
    if check is None or check.status == IdentityCheck.Status.CANCELED:
        return IdentityState(NOT_STARTED)
    if check.status == IdentityCheck.Status.VERIFIED:
        return IdentityState(VERIFIED)
    if check.status == IdentityCheck.Status.PROCESSING:
        return IdentityState(PROCESSING)
    if check.error_code:
        return IdentityState(TRY_AGAIN, PROBLEMS.get(check.error_code, GENERAL_PROBLEM))
    # Started, not finished on Stripe's page: she can open it again.
    return IdentityState(NOT_STARTED)


def refresh(check: IdentityCheck) -> IdentityCheck:
    """Copy what Stripe says now. Raises on a Stripe error."""
    seen = get_provider().get_identity_check(check.stripe_session_id)
    if seen.status in IdentityCheck.Status.values:
        check.status = seen.status
    check.error_code = seen.error_code[:60]
    check.checked_at = timezone.now()
    if check.status == IdentityCheck.Status.VERIFIED and check.verified_at is None:
        check.verified_at = check.checked_at
    check.save(update_fields=["status", "error_code", "checked_at", "verified_at", "updated_at"])
    return check


def current(user: User) -> IdentityState:
    check = IdentityCheck.objects.filter(user=user).first()
    if check is not None and check.status in (
        IdentityCheck.Status.REQUIRES_INPUT,
        IdentityCheck.Status.PROCESSING,
    ):
        try:
            refresh(check)
        except PaymentProviderError:
            logger.warning("identity check %s: Stripe could not be read now", check.pk)
    return state_of(check)


@transaction.atomic
def start(user: User, *, return_to: str) -> str:
    """Stripe's page for her ID and selfie (it works once); she comes back to ``return_to``
    with ``identity=back``. A new session each time, unless she is already verified."""
    check = IdentityCheck.objects.select_for_update().filter(user=user).first()
    if check is not None and check.status == IdentityCheck.Status.VERIFIED:
        raise IdentityAlreadyVerifiedError()
    started = get_provider().start_identity_check(
        email=user.email,
        reference=f"user:{user.pk}",
        return_url=back_to(return_to, "identity", "back"),
        idempotency_key=f"identity-{user.pk}-{new_uuid().hex}",
    )
    values = {
        "stripe_session_id": started.id,
        "status": IdentityCheck.Status.REQUIRES_INPUT,
        "error_code": "",
        "started_at": timezone.now(),
        "checked_at": None,
    }
    IdentityCheck.objects.update_or_create(user=user, defaults=values)
    return started.url


def session_changed(session_id: str) -> None:
    """From Stripe's webhook (``identity.verification_session.*``)."""
    check = IdentityCheck.objects.filter(stripe_session_id=session_id).first()
    if check is not None:
        refresh(check)


def check_can_list(user: User) -> None:
    """With ``SELL_IDENTITY_REQUIRED`` on, listing waits for her ID (409)."""
    if settings.SELL_IDENTITY_REQUIRED and not current(user).verified:
        raise IdentityNotVerifiedError()
