"""The payment provider interface (the team's "plug-in", architecture rule 7).

Orders and checkout talk to a ``PaymentProvider``, never to Stripe directly, so a
second provider (Paystack, for example) is one new class here and a setting.
Amounts go in and out as ``Money`` (whole cents).
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from apps.platform.core.money import Money


@dataclass(frozen=True)
class ProviderPayment:
    """A payment as the provider sees it."""

    id: str
    status: str
    amount: Money
    client_secret: str = field(repr=False)  # the browser needs it; never log it
    amount_received: Money | None = None
    failure_reason: str = ""  # the last attempt's error, for support ("card_declined: ...")
    paid_with: str = ""  # how it was paid, in words ("Visa", "Apple Pay"), once it succeeded


@dataclass(frozen=True)
class ProviderRefund:
    """A refund as the provider sees it. Stripe's statuses: ``pending``,
    ``requires_action``, ``succeeded``, ``failed`` or ``canceled`` (build E33)."""

    id: str
    status: str
    amount: Money
    failure_reason: str = ""


@dataclass(frozen=True)
class TaxAddress:
    """Where the piece goes, as the tax service needs it (build E22). Empty parts
    are left out; outside the US only the country matters."""

    line1: str
    line2: str
    city: str
    state: str
    postal_code: str
    country: str


@dataclass(frozen=True)
class TaxQuote:
    """Tax worked out for one order: added on top of the price.

    ``region`` and ``rate`` say where the tax was charged and at what percentage
    (build E29): ``"US-IL"`` and ``Decimal("10.25")``. Both are empty (``""`` and
    ``None``) when no tax was charged.
    """

    calculation_id: str
    tax: Money
    total: Money
    region: str = ""
    rate: Decimal | None = None


@dataclass(frozen=True)
class ProviderPayoutAccount:
    """A seller's payout account at the provider (Stripe Connect, build E58).

    ``details_submitted``: she finished the provider's form. ``payouts_enabled``: the
    provider can send her money. ``currently_due`` lists what the provider still wants
    from her (empty when nothing). The bank appears only as its name and last four.
    """

    id: str
    details_submitted: bool
    payouts_enabled: bool
    currently_due: tuple[str, ...] = ()
    disabled_reason: str = ""
    bank_name: str = ""
    bank_last4: str = ""
    currency: str = ""


@dataclass(frozen=True)
class ProviderCardSetup:
    """Saving a card for later (a Stripe SetupIntent, build E58). The card shows only
    as its network and last four, once saved (``status == "succeeded"``)."""

    id: str
    status: str
    client_secret: str = field(repr=False)  # the browser needs it; never log it
    payment_method: str = ""
    card_brand: str = ""
    card_last4: str = ""


@dataclass(frozen=True)
class ProviderIdentityCheck:
    """A seller's ID check at the provider (Stripe Identity, build E59).

    ``status``: ``requires_input`` (not done, or refused: ``error_code`` says why),
    ``processing``, ``verified`` or ``canceled``. ``url`` is the provider's own page, where
    she photographs her ID and her face; it works once. Nothing from her ID comes here.
    """

    id: str
    status: str
    url: str = field(default="", repr=False)
    error_code: str = ""


@dataclass(frozen=True)
class ProviderDispute:
    """A chargeback: the buyer's bank took a payment back (build E74).

    ``status`` is Stripe's: ``warning_needs_response``, ``warning_under_review``,
    ``warning_closed`` (an inquiry, not yet a chargeback), ``needs_response``,
    ``under_review``, ``appeal_needs_response``, ``appeal_under_review``, ``won``, ``lost``
    or ``prevented``. ``payment_id`` is the disputed payment (empty if Stripe gives none).
    ``evidence_due_by`` is the last moment to answer, when there is one.
    """

    id: str
    status: str
    reason: str
    amount: Money
    payment_id: str
    evidence_due_by: datetime | None = None


@dataclass(frozen=True)
class ProviderEvent:
    """A webhook event that passed the provider's signature check."""

    id: str
    type: str
    livemode: bool
    payload: dict[str, Any]


class PaymentProvider(Protocol):
    name: str

    def is_reachable(self) -> bool:
        """Whether the provider answers our key right now (the status page, build E69)."""
        ...

    def create_payment(
        self,
        amount: Money,
        *,
        reference: str,
        idempotency_key: str,
        tax_calculation: str = "",
    ) -> ProviderPayment:
        """Start a payment the buyer confirms in the browser.

        The same idempotency key always gives the same payment. ``tax_calculation``
        links a ``calculate_tax`` result, so the provider records the tax when the
        payment succeeds and reverses it on refunds."""
        ...

    def calculate_tax(
        self,
        amount: Money,
        *,
        address: TaxAddress,
        reference: str,
        tax_code: str,
        idempotency_key: str,
    ) -> TaxQuote:
        """Work out the sales tax on one item delivered to ``address`` (tax on top).

        Raises ``TaxAddressError`` when the address cannot be placed."""
        ...

    def get_payment(self, payment_id: str) -> ProviderPayment: ...

    def cancel_payment(self, payment_id: str) -> ProviderPayment: ...

    def refund_payment(
        self, payment_id: str, amount: Money, *, idempotency_key: str
    ) -> ProviderRefund: ...

    def get_refund(self, refund_id: str) -> ProviderRefund:
        """The refund's current state (build E33)."""
        ...

    # ---------- sellers' payouts and card on file (build E58) ----------

    def create_payout_account(
        self, *, email: str, reference: str, idempotency_key: str
    ) -> ProviderPayoutAccount:
        """A payout account for one seller in the US, paid in USD."""
        ...

    def payout_account_link(self, account_id: str, *, return_url: str, refresh_url: str) -> str:
        """A one-time address of the provider's own form, where she enters her bank
        details. They never pass through Samwab."""
        ...

    def get_payout_account(self, account_id: str) -> ProviderPayoutAccount: ...

    def create_customer(self, *, email: str, reference: str, idempotency_key: str) -> str:
        """A customer at the provider, to keep her card on; returns its id."""
        ...

    def start_card_setup(
        self, customer_id: str, *, reference: str, idempotency_key: str
    ) -> ProviderCardSetup:
        """Start saving a card she confirms in the browser, to charge later without her."""
        ...

    def get_card_setup(self, setup_id: str) -> ProviderCardSetup: ...

    # ---------- sellers' ID check (build E59) ----------

    def start_identity_check(
        self, *, email: str, reference: str, return_url: str, idempotency_key: str
    ) -> ProviderIdentityCheck:
        """An ID check (a document and a matching selfie) on the provider's own page."""
        ...

    def get_identity_check(self, check_id: str) -> ProviderIdentityCheck: ...

    def get_dispute(self, dispute_id: str) -> ProviderDispute:
        """A chargeback's current state (build E74)."""
        ...

    def read_webhook(self, body: bytes, signature: str | None) -> ProviderEvent:
        """Check the signature on the raw body and return the event, or raise
        ``WebhookSignatureError``."""
        ...
