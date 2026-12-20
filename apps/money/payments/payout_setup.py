"""Sellers' payouts and card on file: the Figma's S13 "Finish payout setup" (build E58).

Two things before a bag goes live:

- **A payout account**: a Stripe connected account (Express). She types her bank details
  on Stripe's own form, reached by a one-time link; Samwab never sees or stores them.
- **A card on file**: saved with a SetupIntent, charged only for the failed-sale fee.

Stripe decides. Whenever she looks (``current``), what is not finished yet is read again
from Stripe, so a missed webhook never leaves her stuck. A Stripe error while reading
keeps what we knew and is logged; it never blocks the page.
"""

import logging
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.money.payments.exceptions import (
    CardSetupNotFoundError,
    PaymentProviderError,
    PayoutsNotSetUpError,
)
from apps.money.payments.models import PayoutSetup
from apps.money.payments.providers import get_provider
from apps.platform.core.ids import new_uuid
from apps.users.accounts.models import User

logger = logging.getLogger(__name__)

NOT_SET_UP = "not_set_up"
CHECKING = "checking"
ACTION_NEEDED = "action_needed"
SET_UP = "set_up"
SAVED = "saved"


@dataclass(frozen=True)
class PayoutState:
    """What S13 shows: each row's state and the few safe details."""

    account_state: str
    account_started: bool
    bank_name: str
    bank_last4: str
    currency: str
    card_state: str
    card_brand: str
    card_last4: str

    @property
    def ready_to_list(self) -> bool:
        return self.account_state == SET_UP and self.card_state == SAVED


def account_state(setup: PayoutSetup | None) -> str:
    """``not_set_up`` until she finishes Stripe's form; ``set_up`` once Stripe can pay
    her; in between ``action_needed`` (Stripe asks for more) or ``checking``."""
    if setup is None or not setup.stripe_account_id or not setup.details_submitted:
        return NOT_SET_UP
    if setup.payouts_enabled:
        return SET_UP
    return ACTION_NEEDED if setup.requirements_due else CHECKING


def state_of(setup: PayoutSetup | None) -> PayoutState:
    saved = setup is not None and setup.card_saved_at is not None
    return PayoutState(
        account_state=account_state(setup),
        account_started=bool(setup and setup.stripe_account_id),
        bank_name=setup.bank_name if setup else "",
        bank_last4=setup.bank_last4 if setup else "",
        currency=(setup.payout_currency if setup else "") or "",
        card_state=SAVED if saved else NOT_SET_UP,
        card_brand=setup.card_brand if saved and setup else "",
        card_last4=setup.card_last4 if saved and setup else "",
    )


# ---------- reading Stripe again ----------


def refresh_account(setup: PayoutSetup) -> PayoutSetup:
    """Copy what Stripe says about her payout account now. Raises on a Stripe error."""
    seen = get_provider().get_payout_account(setup.stripe_account_id)
    setup.details_submitted = seen.details_submitted
    setup.payouts_enabled = seen.payouts_enabled
    setup.requirements_due = list(seen.currently_due)
    setup.disabled_reason = seen.disabled_reason[:100]
    setup.bank_name = seen.bank_name[:100]
    setup.bank_last4 = seen.bank_last4[:4]
    setup.payout_currency = seen.currency[:3]
    setup.account_checked_at = timezone.now()
    setup.save(
        update_fields=[
            "details_submitted",
            "payouts_enabled",
            "requirements_due",
            "disabled_reason",
            "bank_name",
            "bank_last4",
            "payout_currency",
            "account_checked_at",
            "updated_at",
        ]
    )
    return setup


def refresh_card(setup: PayoutSetup) -> PayoutSetup:
    """Keep the card once Stripe says it is saved. Raises on a Stripe error."""
    seen = get_provider().get_card_setup(setup.card_setup_id)
    if seen.status != "succeeded":
        return setup
    setup.card_payment_method_id = seen.payment_method[:255]
    setup.card_brand = seen.card_brand[:40]
    setup.card_last4 = seen.card_last4[:4]
    setup.card_saved_at = setup.card_saved_at or timezone.now()
    setup.save(
        update_fields=[
            "card_payment_method_id",
            "card_brand",
            "card_last4",
            "card_saved_at",
            "updated_at",
        ]
    )
    return setup


def current(user: User) -> PayoutState:
    """Her payout setup now: anything unfinished is read again from Stripe first."""
    setup = PayoutSetup.objects.filter(user=user).first()
    if setup is None:
        return state_of(None)
    try:
        if setup.stripe_account_id and account_state(setup) != SET_UP:
            refresh_account(setup)
        if setup.card_setup_id and setup.card_saved_at is None:
            refresh_card(setup)
    except PaymentProviderError:
        logger.warning("payout setup %s: Stripe could not be read now", setup.pk)
    return state_of(setup)


# ---------- starting ----------


def _setup_for(user: User) -> PayoutSetup:
    setup, _ = PayoutSetup.objects.select_for_update().get_or_create(user=user)
    return setup


def back_to(path: str, key: str, value: str) -> str:
    """The frontend page she started from, with ``key=value`` added (once)."""
    parts = urlsplit(f"{settings.FRONTEND_URL.rstrip('/')}{path}")
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != key] + [(key, value)]
    return urlunsplit(parts._replace(query=urlencode(query)))


@transaction.atomic
def payout_account_link(user: User, *, return_to: str) -> str:
    """A one-time link to Stripe's form for her bank details. The account is made on the
    first call (once: the key is hers); Stripe sends her back to ``return_to``
    (a path on our site) with ``payouts=back``, or ``payouts=again`` if the link expired."""
    setup = _setup_for(user)
    provider = get_provider()
    if not setup.stripe_account_id:
        account = provider.create_payout_account(
            email=user.email,
            reference=f"user:{user.pk}",
            idempotency_key=f"payout-account-{user.pk}",
        )
        setup.stripe_account_id = account.id
        setup.save(update_fields=["stripe_account_id", "updated_at"])
    return provider.payout_account_link(
        setup.stripe_account_id,
        return_url=back_to(return_to, "payouts", "back"),
        refresh_url=back_to(return_to, "payouts", "again"),
    )


@transaction.atomic
def start_card(user: User) -> str:
    """Start saving her card; returns the client secret the browser confirms it with."""
    setup = _setup_for(user)
    provider = get_provider()
    if not setup.stripe_customer_id:
        setup.stripe_customer_id = provider.create_customer(
            email=user.email,
            reference=f"user:{user.pk}",
            idempotency_key=f"payout-customer-{user.pk}",
        )
    started = provider.start_card_setup(
        setup.stripe_customer_id,
        reference=f"user:{user.pk}",
        idempotency_key=f"card-setup-{user.pk}-{new_uuid().hex}",
    )
    setup.card_setup_id = started.id
    setup.save(update_fields=["stripe_customer_id", "card_setup_id", "updated_at"])
    return started.client_secret


@transaction.atomic
def card_confirmed(user: User, setup_id: str) -> PayoutState:
    """The browser says she confirmed the card: keep it once Stripe agrees."""
    setup = PayoutSetup.objects.select_for_update().filter(user=user).first()
    if setup is None or not setup_id or setup.card_setup_id != setup_id:
        raise CardSetupNotFoundError()
    refresh_card(setup)
    return state_of(setup)


# ---------- from Stripe's webhooks ----------


def card_setup_changed(setup_id: str) -> None:
    setup = PayoutSetup.objects.filter(card_setup_id=setup_id).first()
    if setup is not None:
        refresh_card(setup)


def payout_account_changed(account_id: str) -> None:
    setup = PayoutSetup.objects.filter(stripe_account_id=account_id).first()
    if setup is not None:
        refresh_account(setup)


# ---------- listing ----------


def check_can_list(user: User) -> None:
    """With ``SELL_PAYOUTS_REQUIRED`` on, listing waits for both (409 ``payouts_not_set_up``)."""
    if settings.SELL_PAYOUTS_REQUIRED and not current(user).ready_to_list:
        raise PayoutsNotSetUpError()
