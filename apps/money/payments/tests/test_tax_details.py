"""Where the sales tax was charged and at what rate (build E29), read from Stripe Tax.

Stripe's Tax Calculation object has a top-level ``tax_breakdown``: one entry per rate
applied, each with ``amount`` and ``tax_rate_details`` (``country``, ``state`` as an
ISO 3166-2 code, ``percentage_decimal`` such as "10.25", ``rate_type``). The order's
tax line shows the place (the state) and the rate the buyer paid.
"""

from decimal import Decimal
from typing import Any

from apps.money.payments.providers.base import TaxAddress
from apps.money.payments.providers.fake import FakeProvider
from apps.money.payments.tests.stripe_fakes import RecordingHTTPClient
from apps.money.payments.tests.test_providers import CHICAGO, stripe_with, tax_calculation
from apps.platform.core.money import Money


def breakdown(
    amount: int, percentage: str, *, state: str | None = "IL", **rate: Any
) -> dict[str, Any]:
    return {
        "amount": amount,
        "inclusive": False,
        "tax_rate_details": {
            "country": "US",
            "percentage_decimal": percentage,
            "state": state,
            "tax_type": "sales_tax",
            **rate,
        },
        "taxability_reason": "standard_rated" if amount else "not_collecting",
        "taxable_amount": 1_450_000,
    }


def quote_for(calculation: dict[str, Any]) -> Any:
    http = RecordingHTTPClient(calculation)
    return stripe_with(http).calculate_tax(
        Money(1_450_000), address=CHICAGO, reference="r", tax_code="t", idempotency_key="k"
    )


def test_the_place_and_rate_come_from_the_breakdown() -> None:
    quote = quote_for(tax_calculation(tax_breakdown=[breakdown(148_625, "10.25")]))

    assert quote.region == "US-IL"
    assert quote.rate == Decimal("10.25")


def test_several_rates_in_one_place_add_up() -> None:
    """State and local sales tax may come as separate rates for the same state."""
    quote = quote_for(
        tax_calculation(tax_breakdown=[breakdown(90_625, "6.25"), breakdown(58_000, "4.0")])
    )

    assert quote.region == "US-IL"
    assert quote.rate == Decimal("10.25")


def test_rates_that_charged_nothing_are_left_out() -> None:
    quote = quote_for(
        tax_calculation(
            tax_breakdown=[breakdown(0, "0.0", state=None), breakdown(148_625, "10.25")]
        )
    )

    assert quote.region == "US-IL"
    assert quote.rate == Decimal("10.25")


def test_no_tax_charged_means_no_place_and_no_rate() -> None:
    quote = quote_for(
        tax_calculation(
            tax_amount_exclusive=0,
            amount_total=1_450_000,
            tax_breakdown=[breakdown(0, "0.0", state="NY")],
        )
    )

    assert quote.region == ""
    assert quote.rate is None


def test_an_answer_without_a_breakdown_gives_no_place() -> None:
    quote = quote_for(tax_calculation())

    assert quote.region == ""
    assert quote.rate is None


def test_a_flat_amount_tax_adds_no_percentage() -> None:
    quote = quote_for(
        tax_calculation(
            tax_breakdown=[
                breakdown(148_625, "10.25"),
                breakdown(27, "0.0", rate_type="flat_amount"),
            ]
        )
    )

    assert quote.rate == Decimal("10.25")


def test_a_country_without_a_state_is_the_country_alone() -> None:
    quote = quote_for(tax_calculation(tax_breakdown=[breakdown(148_625, "20.0", state=None)]))

    assert quote.region == "US"


def test_a_state_code_already_with_its_country_is_kept() -> None:
    quote = quote_for(tax_calculation(tax_breakdown=[breakdown(148_625, "10.25", state="US-IL")]))

    assert quote.region == "US-IL"


def test_the_fake_gives_the_place_and_rate_it_charged() -> None:
    fake = FakeProvider()
    fake.tax_bps = {"US-IL": 1025, "GB": 2000}

    illinois = fake.calculate_tax(
        Money(1_000_000), address=CHICAGO, reference="r", tax_code="t", idempotency_key="k"
    )
    london = fake.calculate_tax(
        Money(1_000_000),
        address=TaxAddress("1 Strand", "", "London", "", "WC2N 5HR", "GB"),
        reference="r",
        tax_code="t",
        idempotency_key="k2",
    )
    lagos = fake.calculate_tax(
        Money(1_000_000),
        address=TaxAddress("12 Admiralty Way", "", "Lagos", "Lagos", "106104", "NG"),
        reference="r",
        tax_code="t",
        idempotency_key="k3",
    )

    assert (illinois.region, illinois.rate) == ("US-IL", Decimal("10.25"))
    assert (london.region, london.rate) == ("GB", Decimal("20"))
    assert (lagos.region, lagos.rate) == ("", None)
