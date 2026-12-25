"""A provider that keeps payments in memory. For tests only; never on a server.

Tests act as Stripe with ``set_status`` and ``fail_next``. One shared instance is
used (``fake_provider()``), and a test fixture empties it before every test.
"""

import json
from dataclasses import replace
from decimal import Decimal
from typing import Any

from apps.money.payments.exceptions import PaymentProviderError, TaxAddressError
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
from apps.platform.core.ids import new_uuid
from apps.platform.core.money import Money


class FakeProvider:
    name = "fake"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.down = False  # build E69: the status page sees payments down
        self.payments: dict[str, ProviderPayment] = {}
        self.refunds: dict[str, ProviderRefund] = {}
        self._by_key: dict[str, str] = {}
        self.fail_next = False
        # What a new refund says first (build E33): Stripe often answers "pending".
        self.refund_status_next = "succeeded"
        # Sales tax (E22): rates in basis points by "US-IL" (country and state) or
        # "NG" (country); anywhere else 0, as Stripe Tax answers where there is no
        # registration. Tests set ``tax_location_invalid_next`` to act as an address
        # Stripe cannot place.
        self.tax_bps: dict[str, int] = {}
        self.tax_location_invalid_next = False
        self.calculations: dict[str, dict[str, Any]] = {}
        self._linked: dict[str, str] = {}
        # Sellers' payouts and card on file (build E58).
        self.accounts: dict[str, ProviderPayoutAccount] = {}
        self.account_emails: dict[str, str] = {}
        self.links: list[dict[str, str]] = []
        self.customers: dict[str, str] = {}
        self.card_setups: dict[str, ProviderCardSetup] = {}
        # Sellers' ID checks (build E59).
        self.identity_checks: dict[str, ProviderIdentityCheck] = {}
        self.identity_returns: dict[str, str] = {}
        # Chargebacks (build E74).
        self.disputes: dict[str, ProviderDispute] = {}

    def is_reachable(self) -> bool:
        return not self.down

    def _maybe_fail(self) -> None:
        if self.fail_next:
            self.fail_next = False
            raise PaymentProviderError()

    def create_payment(
        self,
        amount: Money,
        *,
        reference: str,
        idempotency_key: str,
        tax_calculation: str = "",
    ) -> ProviderPayment:
        self._maybe_fail()
        if idempotency_key in self._by_key:
            return self.payments[self._by_key[idempotency_key]]
        payment_id = f"pi_fake_{new_uuid().hex}"
        payment = ProviderPayment(
            id=payment_id,
            status="requires_payment_method",
            amount=amount,
            client_secret=f"{payment_id}_secret_fake",
            amount_received=Money(0, amount.currency),
        )
        self.payments[payment_id] = payment
        self._by_key[idempotency_key] = payment_id
        self._linked[payment_id] = tax_calculation
        return payment

    def linked_calculation(self, payment_id: str) -> str:
        """The tax calculation a payment was created with ("" for none)."""
        return self._linked.get(payment_id, "")

    def calculate_tax(
        self,
        amount: Money,
        *,
        address: TaxAddress,
        reference: str,
        tax_code: str,
        idempotency_key: str,
    ) -> TaxQuote:
        self._maybe_fail()
        if self.tax_location_invalid_next:
            self.tax_location_invalid_next = False
            raise TaxAddressError()
        region = f"{address.country}-{address.state}"
        bps = self.tax_bps.get(region)
        if bps is None:
            region, bps = address.country, self.tax_bps.get(address.country, 0)
        tax = (amount.amount_minor * bps + 5_000) // 10_000  # half up to the cent
        calculation_id = f"taxcalc_fake_{new_uuid().hex}"
        self.calculations[calculation_id] = {
            "amount": amount,
            "address": address,
            "reference": reference,
            "tax_code": tax_code,
            "idempotency_key": idempotency_key,
        }
        return TaxQuote(
            calculation_id=calculation_id,
            tax=Money(tax, amount.currency),
            total=Money(amount.amount_minor + tax, amount.currency),
            region=region if tax else "",
            rate=Decimal(bps) / 100 if tax else None,
        )

    def set_status(
        self,
        payment_id: str,
        status: str,
        *,
        amount_received: int | None = None,
        failure_reason: str = "",
        paid_with: str | None = None,
    ) -> None:
        """Act as Stripe: the payment is now in ``status`` (a succeeded one was paid
        with a Visa card unless ``paid_with`` says otherwise)."""
        payment = self.payments[payment_id]
        if paid_with is None:
            paid_with = "Visa" if status == "succeeded" else ""
        if amount_received is None:
            amount_received = payment.amount.amount_minor if status == "succeeded" else 0
        self.payments[payment_id] = replace(
            payment,
            status=status,
            amount_received=Money(amount_received, payment.amount.currency),
            failure_reason=failure_reason,
            paid_with=paid_with,
        )

    def get_payment(self, payment_id: str) -> ProviderPayment:
        self._maybe_fail()
        return self.payments[payment_id]

    def cancel_payment(self, payment_id: str) -> ProviderPayment:
        self._maybe_fail()
        if self.payments[payment_id].status == "succeeded":
            raise PaymentProviderError()  # as Stripe: a succeeded payment cannot be cancelled
        self.set_status(payment_id, "canceled")
        return self.payments[payment_id]

    def refund_payment(
        self, payment_id: str, amount: Money, *, idempotency_key: str
    ) -> ProviderRefund:
        self._maybe_fail()
        refund_id = f"re_fake_{idempotency_key}"
        if refund_id in self.refunds:  # as Stripe: the same key gives the same refund
            return self.refunds[refund_id]
        refund = ProviderRefund(id=refund_id, status=self.refund_status_next, amount=amount)
        self.refunds[refund.id] = refund
        return refund

    def get_refund(self, refund_id: str) -> ProviderRefund:
        self._maybe_fail()
        return self.refunds[refund_id]

    def set_refund_status(self, refund_id: str, status: str, failure_reason: str = "") -> None:
        """Act as Stripe changing a refund (tests): such as ``pending`` to ``succeeded``."""
        self.refunds[refund_id] = replace(
            self.refunds[refund_id], status=status, failure_reason=failure_reason
        )

    # ---------- sellers' payouts and card on file (build E58) ----------

    def create_payout_account(
        self, *, email: str, reference: str, idempotency_key: str
    ) -> ProviderPayoutAccount:
        self._maybe_fail()
        account_id = f"acct_fake_{idempotency_key}"
        if account_id not in self.accounts:
            self.accounts[account_id] = ProviderPayoutAccount(
                id=account_id,
                details_submitted=False,
                payouts_enabled=False,
                currently_due=("external_account", "individual.ssn_last_4"),
            )
            self.account_emails[account_id] = email
        return self.accounts[account_id]

    def payout_account_link(self, account_id: str, *, return_url: str, refresh_url: str) -> str:
        self._maybe_fail()
        self.links.append(
            {"account": account_id, "return_url": return_url, "refresh_url": refresh_url}
        )
        return f"https://connect.stripe.test/setup/{account_id}/{len(self.links)}"

    def get_payout_account(self, account_id: str) -> ProviderPayoutAccount:
        self._maybe_fail()
        return self.accounts[account_id]

    def finish_payout_account(
        self, account_id: str, *, payouts_enabled: bool = True, bank_last4: str = "0912"
    ) -> None:
        """Act as Stripe (tests): she finished the form; the bank is checked (or not yet)."""
        self.accounts[account_id] = replace(
            self.accounts[account_id],
            details_submitted=True,
            payouts_enabled=payouts_enabled,
            currently_due=(),
            bank_name="STRIPE TEST BANK",
            bank_last4=bank_last4,
            currency="USD",
        )

    def create_customer(self, *, email: str, reference: str, idempotency_key: str) -> str:
        self._maybe_fail()
        customer_id = f"cus_fake_{idempotency_key}"
        self.customers[customer_id] = email
        return customer_id

    def start_card_setup(
        self, customer_id: str, *, reference: str, idempotency_key: str
    ) -> ProviderCardSetup:
        self._maybe_fail()
        setup_id = f"seti_fake_{new_uuid().hex}"
        setup = ProviderCardSetup(
            id=setup_id,
            status="requires_payment_method",
            client_secret=f"{setup_id}_secret_fake",
        )
        self.card_setups[setup_id] = setup
        return setup

    def get_card_setup(self, setup_id: str) -> ProviderCardSetup:
        self._maybe_fail()
        return self.card_setups[setup_id]

    def finish_card_setup(self, setup_id: str, *, brand: str = "Visa", last4: str = "4417") -> None:
        """Act as Stripe (tests): she confirmed the card in the browser."""
        self.card_setups[setup_id] = replace(
            self.card_setups[setup_id],
            status="succeeded",
            payment_method=f"pm_fake_{setup_id}",
            card_brand=brand,
            card_last4=last4,
        )

    # ---------- sellers' ID check (build E59) ----------

    def start_identity_check(
        self, *, email: str, reference: str, return_url: str, idempotency_key: str
    ) -> ProviderIdentityCheck:
        self._maybe_fail()
        check_id = f"vs_fake_{new_uuid().hex}"
        check = ProviderIdentityCheck(
            id=check_id,
            status="requires_input",
            url=f"https://verify.stripe.test/start/{check_id}",
        )
        self.identity_checks[check_id] = check
        self.identity_returns[check_id] = return_url
        return check

    def get_identity_check(self, check_id: str) -> ProviderIdentityCheck:
        self._maybe_fail()
        return self.identity_checks[check_id]

    def finish_identity_check(
        self, check_id: str, status: str = "verified", error: str = ""
    ) -> None:
        """Act as Stripe (tests): she sent her ID; it is processing, verified or refused."""
        self.identity_checks[check_id] = replace(
            self.identity_checks[check_id], status=status, url="", error_code=error
        )

    def open_dispute(self, payment_id: str, **values: Any) -> ProviderDispute:
        """Act as a buyer's bank taking a payment back (tests). Returns the new dispute."""
        payment = self.payments[payment_id]
        dispute = ProviderDispute(
            id=values.pop("id", f"dp_fake_{new_uuid().hex[:12]}"),
            status=values.pop("status", "needs_response"),
            reason=values.pop("reason", "fraudulent"),
            amount=values.pop("amount", payment.amount),
            payment_id=payment_id,
            evidence_due_by=values.pop("evidence_due_by", None),
        )
        self.disputes[dispute.id] = dispute
        return dispute

    def set_dispute_status(self, dispute_id: str, status: str) -> None:
        """Act as Stripe moving a chargeback on (tests): such as to ``won`` or ``lost``."""
        self.disputes[dispute_id] = replace(self.disputes[dispute_id], status=status)

    def get_dispute(self, dispute_id: str) -> ProviderDispute:
        self._maybe_fail()
        return self.disputes[dispute_id]

    def read_webhook(self, body: bytes, signature: str | None) -> ProviderEvent:
        data = json.loads(body)
        return ProviderEvent(
            id=data["id"], type=data["type"], livemode=bool(data["livemode"]), payload=data
        )
