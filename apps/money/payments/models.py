"""Stripe webhook events, stored once each, exactly as Stripe sent them.

The table follows the data model (``stripe_events``): the primary key is Stripe's
own event id (``evt_...``), so a repeated delivery cannot be stored twice.
Each payment event is acted on once (``processed_at``); a failure is kept in
``last_error`` and Stripe's retry tries again.

``payments`` and ``refunds`` follow the data model too; their Stripe id columns
keep the data model's names, while the code calls them provider ids.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.platform.core.models import BaseModel


class StripeEvent(models.Model):
    id = models.CharField(primary_key=True, max_length=255, help_text="Stripe's event id, evt_...")
    type = models.CharField(max_length=100)
    livemode = models.BooleanField()
    payload = models.JSONField()
    received_at = models.DateTimeField(default=timezone.now)
    processed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)

    class Meta:
        db_table = "stripe_events"
        ordering = ("-received_at",)
        indexes = (
            models.Index(fields=("processed_at", "received_at"), name="stripe_events_todo_idx"),
        )

    def __str__(self) -> str:
        return f"{self.id} · {self.type}"


class Payment(BaseModel):
    """One payment at the provider for one order (a PaymentIntent at Stripe).

    The status mirrors the provider's and is only ever copied from what the
    provider says (``services.payment_changed``), never from the browser.
    """

    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="payments")
    provider_payment_id = models.CharField(
        max_length=255, unique=True, db_column="stripe_payment_intent_id"
    )
    charge_type = models.CharField(max_length=20, default="direct")
    kind = models.CharField(max_length=20, default="full")
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    payment_method_type = models.CharField(max_length=30, blank=True)
    off_session = models.BooleanField(default=False)
    status = models.CharField(max_length=30)
    failure_reason = models.CharField(
        max_length=255, blank=True, help_text="The last attempt's error, for support."
    )
    paid_with = models.CharField(
        max_length=40,
        blank=True,
        help_text='How the buyer paid, in words ("Visa", "Apple Pay"), once it succeeded.',
    )
    idempotency_key = models.CharField(max_length=255, unique=True)

    class Meta:
        db_table = "payments"
        ordering = ("-id",)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(kind__in=("full", "reservation_deposit", "remainder")),
                name="payments_kind_is_known",
            ),
        )

    def __str__(self) -> str:
        return f"{self.provider_payment_id} · {self.status}"


class Refund(BaseModel):
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    provider_refund_id = models.CharField(max_length=255, unique=True, db_column="stripe_refund_id")
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    reason = models.CharField(max_length=30)
    reverse_transfer = models.BooleanField(default=False)
    status = models.CharField(max_length=20)
    failure_reason = models.CharField(
        max_length=255, blank=True, help_text="Why the provider could not send it (build E33)."
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "refunds"
        ordering = ("-id",)

    def __str__(self) -> str:
        return f"{self.provider_refund_id} · {self.reason}"


class PayoutSetup(BaseModel):
    """Where a seller is paid and the card kept for the failed-sale fee (S13, build E58).

    Her bank details and card stay at Stripe: here only Stripe's ids, the bank's name and
    last four, the card's network and last four, and what Stripe last said. Stripe's
    answer is read again whenever she looks, so this row never decides on its own.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payout_setup"
    )
    # The payout account (a Stripe connected account, Express).
    stripe_account_id = models.CharField(max_length=255, blank=True, db_index=True)
    details_submitted = models.BooleanField(default=False)
    payouts_enabled = models.BooleanField(default=False)
    requirements_due = models.JSONField(
        default=list, blank=True, help_text="What Stripe still asks her for (its field names)."
    )
    disabled_reason = models.CharField(max_length=100, blank=True)
    bank_name = models.CharField(max_length=100, blank=True)
    bank_last4 = models.CharField(max_length=4, blank=True)
    payout_currency = models.CharField(max_length=3, blank=True)
    account_checked_at = models.DateTimeField(null=True, blank=True)
    # The card on file: charged only for the failed-sale fee.
    stripe_customer_id = models.CharField(max_length=255, blank=True)
    card_setup_id = models.CharField(max_length=255, blank=True, db_index=True)
    card_payment_method_id = models.CharField(max_length=255, blank=True)
    card_brand = models.CharField(max_length=40, blank=True)
    card_last4 = models.CharField(max_length=4, blank=True)
    card_saved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payout_setups"

    def __str__(self) -> str:
        return f"Payout setup of {self.user_id}"


class IdentityCheck(BaseModel):
    """A seller's ID check with Stripe Identity: S1.3 "Confirm it's you" (build E59).

    Only Stripe's session id, its status and, when refused, its reason code. Her ID, her
    selfie and what they say stay with Stripe. One row each: a new try replaces the session.
    """

    class Status(models.TextChoices):
        REQUIRES_INPUT = "requires_input", "Not finished, or refused"
        PROCESSING = "processing", "Stripe is checking"
        VERIFIED = "verified", "Verified"
        CANCELED = "canceled", "Cancelled"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="identity_check"
    )
    stripe_session_id = models.CharField(max_length=255, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.REQUIRES_INPUT)
    error_code = models.CharField(
        max_length=60, blank=True, help_text="Stripe's reason, when refused."
    )
    started_at = models.DateTimeField()
    checked_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "identity_checks"

    def __str__(self) -> str:
        return f"ID check of {self.user_id}: {self.status}"


class Dispute(BaseModel):
    """A chargeback (build E74): the buyer's bank took a payment back and the business has
    a deadline to answer with evidence.

    Like payments and refunds, the row only mirrors what Stripe says
    (``services.dispute_changed``). Staff answer in Stripe's dashboard; finance is emailed
    when one opens and when it is decided.
    """

    # Stripe's statuses after which nothing more happens.
    CLOSED = ("won", "lost", "warning_closed", "prevented")

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="disputes")
    provider_dispute_id = models.CharField(
        max_length=255, unique=True, db_column="stripe_dispute_id"
    )
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    reason = models.CharField(
        max_length=40, help_text="The buyer's bank's reason, as Stripe names it."
    )
    status = models.CharField(max_length=30)
    evidence_due_by = models.DateTimeField(
        null=True, blank=True, help_text="The last moment to answer in Stripe's dashboard."
    )
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "disputes"
        ordering = ("-id",)

    def __str__(self) -> str:
        return f"{self.provider_dispute_id} · {self.status}"

    @property
    def is_closed(self) -> bool:
        return self.status in self.CLOSED
