"""Chargebacks (build E74; roadmap build 38, events ``payments.dispute.opened`` / ``closed``).

When a buyer's bank takes a payment back, Stripe opens a dispute, takes the money and
the dispute fee from the balance, and gives a deadline to answer with evidence (usually
7 to 21 days). Before E74 nothing here noticed. Now:

1. Stripe's ``charge.dispute.*`` webhooks wake ``dispute_changed``, which reads the
   dispute from Stripe (Stripe's answer decides, never the event, as for payments).
2. A dispute on one of our payments is kept in ``disputes`` and shown in the admin
   (Money → Chargebacks), with its amount, reason, status and deadline.
3. Finance is emailed when one opens (with the deadline) and when it is decided.
   ``FINANCE_ALERT_EMAIL``, or ``ERROR_ALERT_EMAIL`` until a finance address is set.
4. Each change goes to the audit log.

Staff answer in Stripe's dashboard (Payments → Disputes); nothing is sent to the bank
from here. Holding a seller's payout waits for payouts, which aren't built yet.
"""

import logging
import uuid
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.money.payments.models import Dispute, Payment
from apps.money.payments.providers import get_provider
from apps.money.payments.providers.base import ProviderDispute
from apps.platform.audit import services as audit
from apps.platform.core.money import Money

logger = logging.getLogger(__name__)

# Stripe's reasons, in words for the email and the admin.
REASONS = {
    "bank_cannot_process": "the bank couldn't process it",
    "check_returned": "a returned check",
    "credit_not_processed": "a refund the buyer says they didn't get",
    "customer_initiated": "the buyer asked their bank",
    "debit_not_authorized": "a debit the buyer says they didn't allow",
    "duplicate": "charged twice, the buyer says",
    "fraudulent": "the card holder says they didn't make the payment",
    "general": "no reason given",
    "incorrect_account_details": "wrong account details",
    "insufficient_funds": "not enough money in the account",
    "noncompliant": "card network rules",
    "product_not_received": "the buyer says the piece didn't arrive",
    "product_unacceptable": "the buyer says the piece isn't as described",
    "subscription_canceled": "a cancelled subscription",
    "unrecognized": "the buyer doesn't recognise the payment",
}

OUTCOMES = {
    "won": "won: the bank gave the money back",
    "lost": "lost: the bank kept the money for the buyer",
    "warning_closed": "closed without becoming a chargeback",
    "prevented": "stopped before it became a chargeback",
}


def reason_in_words(reason: str) -> str:
    return REASONS.get(reason, reason.replace("_", " "))


@transaction.atomic
def dispute_changed(provider_dispute_id: str, *, source: str) -> Dispute | None:
    """Read the dispute from the provider and record it. Disputes on payments that are
    not ours are ignored. Safe to repeat: a repeated or late event changes nothing."""
    seen = get_provider().get_dispute(provider_dispute_id)
    payment = (
        Payment.objects.select_related("order").filter(provider_payment_id=seen.payment_id).first()
        if seen.payment_id
        else None
    )
    if payment is None:
        logger.info("dispute %s is not on a payment of ours (%s)", seen.id, source)
        return None
    found = (
        Dispute.objects.select_for_update(of=("self",)).filter(provider_dispute_id=seen.id).first()
    )
    if found is None:
        found = Dispute.objects.create(
            payment=payment,
            provider_dispute_id=seen.id,
            amount_minor=seen.amount.amount_minor,
            currency=seen.amount.currency,
            reason=seen.reason[:40],
            status=seen.status[:30],
            evidence_due_by=seen.evidence_due_by,
            closed_at=timezone.now() if seen.status in Dispute.CLOSED else None,
        )
        audit.record(
            "opened",
            found,
            by=None,
            changes={
                "status": seen.status,
                "reason": seen.reason,
                "amount": seen.amount.amount_minor,
            },
        )
        logger.warning("dispute %s opened on %s (%s)", seen.id, payment.provider_payment_id, source)
        _email_later(found, opened=True)
        return found
    was = found.status
    changed = _copy(found, seen)
    if not changed:
        return found
    audit.record("changed", found, by=None, changes=changed)
    logger.warning("dispute %s is %s (%s)", seen.id, found.status, source)
    if found.status in Dispute.CLOSED and was not in Dispute.CLOSED:
        _email_later(found, opened=False)
    return found


def _copy(found: Dispute, seen: ProviderDispute) -> dict[str, list[object]]:
    changes: dict[str, list[object]] = {}
    for name, value in (
        ("status", seen.status[:30]),
        ("reason", seen.reason[:40]),
        ("amount_minor", seen.amount.amount_minor),
        ("evidence_due_by", seen.evidence_due_by),
    ):
        before = getattr(found, name)
        if before != value:
            changes[name] = [
                str(before) if before is not None else None,
                str(value) if value is not None else None,
            ]
            setattr(found, name, value)
    if not changes:
        return changes
    if found.status in Dispute.CLOSED and found.closed_at is None:
        found.closed_at = timezone.now()
    found.save()
    return changes


def _email_later(dispute: Dispute, *, opened: bool) -> None:
    to = settings.FINANCE_ALERT_EMAIL
    if not to:
        return
    dispute_id = dispute.pk
    transaction.on_commit(lambda: _send(dispute_id, opened=opened, to=to))


def _send(dispute_id: uuid.UUID, *, opened: bool, to: str) -> None:
    dispute = Dispute.objects.select_related("payment__order").get(pk=dispute_id)
    subject, body = message(dispute, opened=opened)
    try:
        send_mail(subject, body, None, [to])
    except Exception:
        # Logged as an error, so the error alert (core/alerts.py) also tells someone.
        logger.exception("dispute %s: the email to finance failed", dispute.provider_dispute_id)


def message(dispute: Dispute, *, opened: bool) -> tuple[str, str]:
    """The email to finance: the order, the amount and what to do. No buyer details."""
    order = dispute.payment.order.order_number
    amount = Money(dispute.amount_minor, dispute.currency.upper())
    if opened:
        subject = f"Chargeback on order {order}: {amount}"
        due = "no deadline given"
        if dispute.evidence_due_by:
            local = timezone.localtime(dispute.evidence_due_by, ZoneInfo(settings.VAULT_TIMEZONE))
            due = f"{local:%A %d %B %Y, %H:%M} (Chicago time)"
        lines = [
            f"The buyer's bank has taken back {amount} from order {order}.",
            "",
            f"Reason: {reason_in_words(dispute.reason)}.",
            f"Status: {dispute.status.replace('_', ' ')}.",
            f"Answer by: {due}.",
            "",
            "What to do: open Stripe's dashboard, Payments, Disputes, and answer with "
            "evidence before the deadline (the order, the passport, the courier hand-over "
            "and tracking, and any messages). Without an answer the dispute is lost.",
            "The Samwab admin shows it under Money, Chargebacks.",
        ]
    else:
        outcome = OUTCOMES.get(dispute.status, dispute.status.replace("_", " "))
        subject = f"Chargeback on order {order}: {outcome.split(':')[0]}"
        lines = [
            f"The chargeback of {amount} on order {order} is {outcome}.",
            "",
            "Details are in Stripe's dashboard (Payments, Disputes) and in the Samwab admin "
            "under Money, Chargebacks.",
        ]
    return subject, "\n".join(lines)
