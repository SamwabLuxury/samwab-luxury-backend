"""Stripe, through the official ``stripe`` package (version 17, API ``2026-11-18``).

Payments are PaymentIntents with automatic payment methods: the web app confirms
them with Stripe Elements using ``client_secret``. Every create call sends our
idempotency key, so a retry never charges twice.
"""

import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import stripe

from apps.money.payments.exceptions import (
    PaymentProviderError,
    TaxAddressError,
    WebhookSignatureError,
)
from apps.money.payments.providers.base import (
    ProviderCardSetup,
    ProviderDispute,
    ProviderEvent,
    ProviderIdentityCheck,
    ProviderPayment,
    ProviderPayoutAccount,
    ProviderRefund,
    TaxAddress,
    TaxQuote,
)
from apps.platform.core.money import Money

logger = logging.getLogger(__name__)

# Card networks as Stripe names them (payment_method_details.card.brand), in words.
CARD_BRANDS = {
    "amex": "American Express",
    "cartes_bancaires": "Cartes Bancaires",
    "diners": "Diners Club",
    "discover": "Discover",
    "eftpos_au": "eftpos",
    "interac": "Interac",
    "jcb": "JCB",
    "link": "Link",
    "mastercard": "Mastercard",
    "unionpay": "UnionPay",
    "visa": "Visa",
}
WALLETS = {"apple_pay": "Apple Pay", "google_pay": "Google Pay", "link": "Link"}


def paid_with(charge: Any) -> str:
    """How a charge was paid, in words: the wallet if there was one ("Apple Pay"),
    else the card's network ("Visa"), else the method's type ("Us bank account").
    ``charge`` is the PaymentIntent's expanded ``latest_charge`` (a dict) or None."""
    if not isinstance(charge, dict):
        return ""
    details = charge.get("payment_method_details") or {}
    card = details.get("card") or {}
    wallet = str((card.get("wallet") or {}).get("type") or "")
    if wallet:
        return WALLETS.get(wallet, wallet.replace("_", " ").capitalize())
    brand = str(card.get("brand") or "")
    if brand:
        return CARD_BRANDS.get(brand, brand.replace("_", " ").capitalize())
    kind = str(details.get("type") or "")
    return WALLETS.get(kind, kind.replace("_", " ").capitalize())


def _refund(refund: Any) -> ProviderRefund:
    return ProviderRefund(
        id=refund.id,
        status=refund.status or "",
        amount=Money(refund.amount, refund.currency.upper()),
        failure_reason=getattr(refund, "failure_reason", None) or "",
    )


def _where_taxed(breakdown: list[dict[str, Any]]) -> tuple[str, Decimal | None]:
    """Where tax was charged (``"US-IL"``) and the percentage paid (``Decimal("10.25")``),
    from a Tax Calculation's ``tax_breakdown`` (build E29). Only rates that charged
    something count; several percentage rates for one place add up; a flat amount
    (such as a delivery fee) adds no percentage. Nothing charged: ``("", None)``."""
    charged = [entry for entry in breakdown if entry.get("amount")]
    if not charged:
        return "", None
    details = charged[0].get("tax_rate_details") or {}
    country = str(details.get("country") or "")
    state = str(details.get("state") or "")
    region = state if "-" in state else "-".join(part for part in (country, state) if part)
    rate = sum(
        (
            Decimal(str(entry["tax_rate_details"].get("percentage_decimal") or "0"))
            for entry in charged
            if (entry.get("tax_rate_details") or {}).get("rate_type") != "flat_amount"
        ),
        Decimal(0),
    )
    return region, rate


def _payout_account(account: Any) -> ProviderPayoutAccount:
    data = account.to_dict() if hasattr(account, "to_dict") else dict(account)
    requirements = data.get("requirements") or {}
    banks = [
        item
        for item in ((data.get("external_accounts") or {}).get("data") or [])
        if item.get("object") == "bank_account"
    ]
    bank = next((item for item in banks if item.get("default_for_currency")), None) or (
        banks[0] if banks else {}
    )
    return ProviderPayoutAccount(
        id=str(data.get("id") or ""),
        details_submitted=bool(data.get("details_submitted")),
        payouts_enabled=bool(data.get("payouts_enabled")),
        currently_due=tuple(str(item) for item in requirements.get("currently_due") or ()),
        disabled_reason=str(requirements.get("disabled_reason") or ""),
        bank_name=str(bank.get("bank_name") or ""),
        bank_last4=str(bank.get("last4") or ""),
        currency=str(bank.get("currency") or data.get("default_currency") or "").upper(),
    )


def _card_setup(setup: Any) -> ProviderCardSetup:
    data = setup.to_dict() if hasattr(setup, "to_dict") else dict(setup)
    method = data.get("payment_method")
    card = (method.get("card") or {}) if isinstance(method, dict) else {}
    brand = str(card.get("brand") or "")
    return ProviderCardSetup(
        id=str(data.get("id") or ""),
        status=str(data.get("status") or ""),
        client_secret=str(data.get("client_secret") or ""),
        payment_method=str(method.get("id") if isinstance(method, dict) else method or ""),
        card_brand=CARD_BRANDS.get(brand, brand.replace("_", " ").capitalize()),
        card_last4=str(card.get("last4") or ""),
    )


def _identity_check(session: Any) -> ProviderIdentityCheck:
    data = session.to_dict() if hasattr(session, "to_dict") else dict(session)
    error = data.get("last_error") or {}
    return ProviderIdentityCheck(
        id=str(data.get("id") or ""),
        status=str(data.get("status") or ""),
        url=str(data.get("url") or ""),
        error_code=str(error.get("code") or ""),
    )


def _dispute(dispute: Any) -> ProviderDispute:
    data = dispute.to_dict() if hasattr(dispute, "to_dict") else dict(dispute)
    payment = data.get("payment_intent")
    due = (data.get("evidence_details") or {}).get("due_by")
    return ProviderDispute(
        id=str(data.get("id") or ""),
        status=str(data.get("status") or ""),
        reason=str(data.get("reason") or ""),
        amount=Money(int(data.get("amount") or 0), str(data.get("currency") or "usd").upper()),
        payment_id=str(payment.get("id") if isinstance(payment, dict) else payment or ""),
        evidence_due_by=datetime.fromtimestamp(int(due), tz=UTC) if due else None,
    )


class StripeProvider:
    name = "stripe"

    def __init__(
        self, *, secret_key: str, webhook_secret: str, http_client: stripe.HTTPClient | None = None
    ) -> None:
        self._client = stripe.StripeClient(
            secret_key, max_network_retries=2, http_client=http_client
        )
        # The status page's check must answer fast, so it never retries.
        self._quick = stripe.StripeClient(
            secret_key, max_network_retries=0, http_client=http_client
        )
        self._webhook_secret = webhook_secret

    def _call(self, what: str, request: Any) -> ProviderPayment:
        try:
            intent = request()
        except stripe.StripeError as failure:
            # Logged with Stripe's request id for support; the message never reaches users.
            logger.warning(
                "stripe %s failed: %s (request %s)", what, failure.code, failure.request_id
            )
            raise PaymentProviderError() from failure
        currency = intent.currency.upper()
        data = intent.to_dict()  # Stripe objects are not dicts; optional fields may be absent
        error = data.get("last_payment_error") or {}
        reason = ": ".join(part for part in (error.get("code"), error.get("message")) if part)
        received = data.get("amount_received")
        return ProviderPayment(
            id=intent.id,
            status=intent.status,
            amount=Money(intent.amount, currency),
            client_secret=intent.client_secret or "",
            amount_received=None if received is None else Money(received, currency),
            failure_reason=reason,
            paid_with=paid_with(data.get("latest_charge")),
        )

    def create_payment(
        self,
        amount: Money,
        *,
        reference: str,
        idempotency_key: str,
        tax_calculation: str = "",
    ) -> ProviderPayment:
        params: Any = {
            "amount": amount.amount_minor,
            "currency": amount.currency.lower(),
            "automatic_payment_methods": {"enabled": True},
            "metadata": {"reference": reference},
        }
        if tax_calculation:
            # Stripe's "basic" Stripe Tax with PaymentIntents: the linked calculation
            # becomes a tax transaction when the payment succeeds, and refunds reverse
            # it. Storing the id in metadata alone would not (docs.stripe.com/tax/
            # payment-intent/simplified).
            params["hooks"] = {"inputs": {"tax": {"calculation": tax_calculation}}}
        return self._call(
            "create",
            lambda: self._client.v1.payment_intents.create(
                params, options={"idempotency_key": idempotency_key}
            ),
        )

    def calculate_tax(
        self,
        amount: Money,
        *,
        address: TaxAddress,
        reference: str,
        tax_code: str,
        idempotency_key: str,
    ) -> TaxQuote:
        where = {
            "line1": address.line1,
            "line2": address.line2,
            "city": address.city,
            "state": address.state,
            "postal_code": address.postal_code,
            "country": address.country,
        }
        params: Any = {
            "currency": amount.currency.lower(),
            "line_items": [
                {
                    "amount": amount.amount_minor,
                    "reference": reference,
                    "tax_code": tax_code,
                    "tax_behavior": "exclusive",  # prices are shown before tax (D69)
                }
            ],
            "customer_details": {
                "address": {name: value for name, value in where.items() if value},
                "address_source": "shipping",
            },
        }
        try:
            calculation = self._client.v1.tax.calculations.create(
                params, options={"idempotency_key": idempotency_key}
            )
        except stripe.StripeError as failure:
            logger.warning(
                "stripe tax calculation failed: %s (request %s)",
                failure.code,
                failure.request_id,
            )
            if failure.code == "customer_tax_location_invalid":
                raise TaxAddressError() from failure
            raise PaymentProviderError() from failure
        currency = calculation.currency.upper()
        region, rate = _where_taxed(calculation.to_dict().get("tax_breakdown") or [])
        return TaxQuote(
            calculation_id=calculation.id or "",
            tax=Money(calculation.tax_amount_exclusive, currency),
            total=Money(calculation.amount_total, currency),
            region=region,
            rate=rate,
        )

    def is_reachable(self) -> bool:
        """One payment intent listed: a call this site's key can always make.

        Only no connection, a refused key or Stripe's own failure count as down; any other
        answer means Stripe heard us.
        """
        try:
            self._quick.v1.payment_intents.list({"limit": 1})
        except (stripe.APIConnectionError, stripe.AuthenticationError, stripe.APIError):
            logger.warning("Stripe did not answer the status check", exc_info=True)
            return False
        except stripe.StripeError:
            return True
        return True

    def get_payment(self, payment_id: str) -> ProviderPayment:
        # The latest charge, expanded, says how it was paid ("Visa", "Apple Pay").
        return self._call(
            "retrieve",
            lambda: self._client.v1.payment_intents.retrieve(
                payment_id, {"expand": ["latest_charge"]}
            ),
        )

    def cancel_payment(self, payment_id: str) -> ProviderPayment:
        return self._call("cancel", lambda: self._client.v1.payment_intents.cancel(payment_id))

    def refund_payment(
        self, payment_id: str, amount: Money, *, idempotency_key: str
    ) -> ProviderRefund:
        params: Any = {"payment_intent": payment_id, "amount": amount.amount_minor}
        try:
            refund = self._client.v1.refunds.create(
                params, options={"idempotency_key": idempotency_key}
            )
        except stripe.StripeError as failure:
            logger.warning(
                "stripe refund failed: %s (request %s)", failure.code, failure.request_id
            )
            raise PaymentProviderError() from failure
        return _refund(refund)

    def get_refund(self, refund_id: str) -> ProviderRefund:
        try:
            refund = self._client.v1.refunds.retrieve(refund_id)
        except stripe.StripeError as failure:
            logger.warning(
                "stripe refund read failed: %s (request %s)", failure.code, failure.request_id
            )
            raise PaymentProviderError() from failure
        return _refund(refund)

    # ---------- sellers' payouts and card on file (build E58) ----------

    def _connect(self, what: str, request: Any) -> Any:
        try:
            return request()
        except stripe.StripeError as failure:
            logger.warning(
                "stripe %s failed: %s (request %s)", what, failure.code, failure.request_id
            )
            raise PaymentProviderError() from failure

    def create_payout_account(
        self, *, email: str, reference: str, idempotency_key: str
    ) -> ProviderPayoutAccount:
        # A connected account that Samwab is responsible for (fees and losses), with
        # Stripe's Express dashboard for her; Stripe collects her details and bank.
        params: Any = {
            "country": "US",
            "email": email,
            "business_type": "individual",
            "default_currency": "usd",
            "controller": {
                "fees": {"payer": "application"},
                "losses": {"payments": "application"},
                "stripe_dashboard": {"type": "express"},
            },
            "capabilities": {"transfers": {"requested": True}},
            "business_profile": {
                "product_description": "Sells pre-owned luxury bags through Samwab Luxury",
            },
            "metadata": {"reference": reference},
        }
        account = self._connect(
            "account create",
            lambda: self._client.v1.accounts.create(
                params, options={"idempotency_key": idempotency_key}
            ),
        )
        return _payout_account(account)

    def payout_account_link(self, account_id: str, *, return_url: str, refresh_url: str) -> str:
        params: Any = {
            "account": account_id,
            "type": "account_onboarding",
            "return_url": return_url,
            "refresh_url": refresh_url,
            "collection_options": {"fields": "currently_due"},
        }
        link = self._connect("account link", lambda: self._client.v1.account_links.create(params))
        return str(link.url)

    def get_payout_account(self, account_id: str) -> ProviderPayoutAccount:
        account = self._connect(
            "account read", lambda: self._client.v1.accounts.retrieve(account_id)
        )
        return _payout_account(account)

    def create_customer(self, *, email: str, reference: str, idempotency_key: str) -> str:
        params: Any = {"email": email, "metadata": {"reference": reference}}
        customer = self._connect(
            "customer create",
            lambda: self._client.v1.customers.create(
                params, options={"idempotency_key": idempotency_key}
            ),
        )
        return str(customer.id)

    def start_card_setup(
        self, customer_id: str, *, reference: str, idempotency_key: str
    ) -> ProviderCardSetup:
        params: Any = {
            "customer": customer_id,
            "usage": "off_session",
            "payment_method_types": ["card"],
            "metadata": {"reference": reference},
        }
        setup = self._connect(
            "setup create",
            lambda: self._client.v1.setup_intents.create(
                params, options={"idempotency_key": idempotency_key}
            ),
        )
        return _card_setup(setup)

    def get_card_setup(self, setup_id: str) -> ProviderCardSetup:
        setup = self._connect(
            "setup read",
            lambda: self._client.v1.setup_intents.retrieve(
                setup_id, {"expand": ["payment_method"]}
            ),
        )
        return _card_setup(setup)

    # ---------- sellers' ID check (build E59) ----------

    def start_identity_check(
        self, *, email: str, reference: str, return_url: str, idempotency_key: str
    ) -> ProviderIdentityCheck:
        # Stripe's hosted page: a photo ID and a live selfie that must match it. Samwab
        # keeps only the outcome; the images and details stay with Stripe.
        params: Any = {
            "type": "document",
            "options": {
                "document": {
                    "allowed_types": ["driving_license", "passport", "id_card"],
                    "require_live_capture": True,
                    "require_matching_selfie": True,
                }
            },
            "provided_details": {"email": email},
            "return_url": return_url,
            "metadata": {"reference": reference},
        }
        session = self._connect(
            "identity create",
            lambda: self._client.v1.identity.verification_sessions.create(
                params, options={"idempotency_key": idempotency_key}
            ),
        )
        return _identity_check(session)

    def get_identity_check(self, check_id: str) -> ProviderIdentityCheck:
        session = self._connect(
            "identity read",
            lambda: self._client.v1.identity.verification_sessions.retrieve(check_id),
        )
        return _identity_check(session)

    def get_dispute(self, dispute_id: str) -> ProviderDispute:
        dispute = self._connect(
            "dispute read", lambda: self._client.v1.disputes.retrieve(dispute_id)
        )
        return _dispute(dispute)

    def read_webhook(self, body: bytes, signature: str | None) -> ProviderEvent:
        if not self._webhook_secret:
            raise WebhookSignatureError("No webhook secret is set (STRIPE_WEBHOOK_SECRET).")
        try:
            event = self._client.construct_event(body, signature, self._webhook_secret)
        except (stripe.SignatureVerificationError, ValueError) as refused:
            # ValueError covers a body that is signed but is not JSON.
            raise WebhookSignatureError() from refused
        return ProviderEvent(
            id=event.id, type=event.type, livemode=bool(event.livemode), payload=json.loads(body)
        )
