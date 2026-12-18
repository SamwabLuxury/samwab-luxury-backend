"""The sell flow's step 5 (build E42): a price range for an accepted bag.

ML handoff: ``price_recommendations`` (comparables_v1; ok or insufficient_data,
which goes to staff; staff override kept beside), ``price_adjustment_rules``
(versioned grade and completeness basis points), "Price story", and
``GET …/payout-preview/`` (25% consignment fee).
"""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.inventory.catalog.models import ComparableSale, ProductModel
from apps.inventory.submissions import review
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService
from apps.inventory.submissions.tests.test_originality import (
    confirmed,
    live_thresholds,
    originality,
    reviewer,
)
from apps.platform.audit.models import AuditEvent
from apps.shop.pricing import services
from apps.shop.pricing.models import PriceAdjustmentRules, PriceRecommendation
from apps.shop.pricing.services import quantile, rules_in_force
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db


def sales(*rows: tuple[int, str], days_ago: int = 10, design: str = "classic-flap-medium") -> None:
    """Past sales of a design: (dollars, grade) each."""
    found = ProductModel.objects.select_related("brand", "category").get(slug=design)
    for dollars, grade in rows:
        ComparableSale.objects.create(
            category=found.category,
            brand=found.brand,
            product_model=found,
            source="auction",
            source_url="https://auction.example/lot/1",
            condition_grade=grade,
            price_minor=dollars * 100,
            sold_on=timezone.localdate() - timedelta(days=days_ago),
        )


def staff() -> Any:
    from apps.users.accounts.models import User

    found = User.objects.filter(email="reviewer@samwab.com").first()
    return found or reviewer()


def accepted(
    client: Client,
    *past: tuple[int, str],
    grade: str = "excellent",
    completeness: list[str] | None = None,
    old: tuple[tuple[int, str], ...] = (),
) -> SellSubmission:
    """Confirmed, then the past sales, then staff accept."""
    submission, _ = confirmed(client)
    sales(*past)
    sales(*old, days_ago=400)
    SellSubmission.objects.filter(pk=submission.pk).update(completeness=completeness or [])
    submission.refresh_from_db()
    review.staff_decide(submission, decision="accept", by=staff(), grade=grade)
    submission.refresh_from_db()
    return submission


def price(client: Client, submission: SellSubmission) -> Any:
    return client.get(f"{SELL}{submission.pk}/status/").json()["price"]


def money(dollars: int) -> dict[str, Any]:
    from apps.platform.core.api.money import MoneySerializer
    from apps.platform.core.money import Money

    return dict(MoneySerializer(Money(dollars * 100, "USD")).data)


# ---------- the rules ----------


def test_launch_rules() -> None:
    rules = rules_in_force()
    assert rules is not None
    assert rules.version == 1
    assert rules.grade_bps == {
        "new": 1500,
        "excellent": 0,
        "very_good": -600,
        "good": -1200,
        "fair": -2500,
    }
    assert rules.completeness_bps["box"] == 300
    assert (rules.window_days, rules.min_sales, rules.round_to_minor) == (365, 3, 5000)
    rules.full_clean()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("grade_bps", {"excellent": 0}),
        ("grade_bps", {"new": 1.5, "excellent": 0, "very_good": 0, "good": 0, "fair": 0}),
        ("completeness_bps", {"strap": 100}),
        ("completeness_bps", {"box": 9000}),
    ],
)
def test_rules_must_name_known_grades_and_items(field: str, value: Any) -> None:
    from django.core.exceptions import ValidationError

    rules = rules_in_force()
    assert rules is not None
    setattr(rules, field, value)
    with pytest.raises(ValidationError):
        rules.clean()


def test_quartiles() -> None:
    from decimal import Decimal

    prices = [Decimal(p) for p in (100, 200, 300, 400, 500)]
    assert quantile(prices, Decimal("0.25")) == 200
    assert quantile(prices, Decimal("0.5")) == 300
    assert quantile(prices, Decimal("0.75")) == 400
    assert quantile([Decimal(7)], Decimal("0.5")) == 7


# ---------- the range ----------


def test_same_grade_sales_make_the_range(client: Client, service: FakeService) -> None:
    submission = accepted(
        client,
        (7000, "excellent"),
        (7400, "excellent"),
        (7800, "excellent"),
        (8200, "excellent"),
        (3000, "fair"),  # another grade: not needed, enough of hers
        old=((9000, "excellent"),),  # too old
    )

    found = PriceRecommendation.objects.get(submission=submission)
    assert (found.status, found.grade, found.same_grade_only) == ("ok", "excellent", True)
    assert len(found.comparable_sales) == 4
    # quartiles 7300 / 7600 / 7900, rounded to $50: low down, typical nearest, high up
    assert (found.low_minor, found.typical_minor, found.high_minor) == (730000, 760000, 790000)
    assert found.adjustment_rules == rules_in_force()

    body = price(client, submission)
    assert body == {
        "status": "ready",
        "set_by": "recent_sales",
        "low": money(7300),
        "typical": money(7600),
        "high": money(7900),
        "message": "Based on 4 sales of the Chanel Classic Flap in Excellent condition "
        "over the last 12 months.",
        "reasons": [],
        "market_asking": None,
    }
    response = client.get(f"{SELL}{submission.pk}/status/")
    text = response.content.decode()
    # The outside sale's link and its price never reach her. Compare numbers, not text: a
    # photo's random file name can contain "8200" (CI run #144, 18 Dec, build E54d).
    assert "auction.example" not in text
    assert 820000 not in _numbers(response.json())
    assert "8,200" not in text


def test_other_grades_are_moved_to_hers(client: Client, service: FakeService) -> None:
    # Good is -12% against Excellent; Very good -6%. Her bag: Good.
    submission = accepted(
        client,
        (8000, "excellent"),
        (8000, "excellent"),
        (7520, "very_good"),
        (5000, ""),
        grade="good",
    )

    found = PriceRecommendation.objects.get(submission=submission)
    assert (found.same_grade_only, len(found.comparable_sales)) == (False, 3)  # no grade: left out
    # 8000 x 0.88 = 7040; 7520 x 0.88 / 0.94 = 7040
    assert (found.low_minor, found.typical_minor, found.high_minor) == (700000, 705000, 705000)
    assert price(client, submission)["message"] == (
        "Based on 3 sales of the Chanel Classic Flap over the last 12 months, "
        "adjusted to Good condition."
    )


def test_what_comes_with_it_moves_the_range_up(client: Client, service: FakeService) -> None:
    submission = accepted(client, *[(10000, "excellent")] * 3, completeness=["dust_bag", "box"])

    found = PriceRecommendation.objects.get(submission=submission)
    # box +3%, dust bag +2%: 10000 x 1.05
    assert (found.low_minor, found.typical_minor, found.high_minor) == (1050000, 1050000, 1050000)
    assert found.adjustments == [
        {
            "code": "dust_bag",
            "label": "Dust bag included",
            "direction": "up",
            "amount_minor": 20000,
        },
        {"code": "box", "label": "Box included", "direction": "up", "amount_minor": 30000},
    ]
    assert price(client, submission)["reasons"] == [
        {"code": "dust_bag", "label": "Dust bag included", "direction": "up"},
        {"code": "box", "label": "Box included", "direction": "up"},
    ]


def test_too_few_sales_goes_to_a_specialist(client: Client, service: FakeService) -> None:
    submission = accepted(client, (7000, "excellent"), (7400, "good"))

    found = PriceRecommendation.objects.get(submission=submission)
    assert found.status == "insufficient_data"
    assert found.range_minor() is None
    body = price(client, submission)
    assert body["status"] == "specialist"
    assert body["low"] is None and body["set_by"] is None
    assert body["message"].startswith("There aren't enough recent sales")


def test_no_grade_goes_to_a_specialist(client: Client, service: FakeService) -> None:
    submission = accepted(client, *[(7000, "excellent")] * 3, grade="")
    found = PriceRecommendation.objects.get(submission=submission)
    assert (found.status, found.grade) == ("insufficient_data", "")


def test_staff_grade_wins_over_the_model_and_the_seller(
    client: Client, service: FakeService
) -> None:
    submission, run = confirmed(client)
    sales(*[(7000, "good")] * 3)
    SellSubmission.objects.filter(pk=submission.pk).update(declared_condition="excellent")
    originality(client, run, score=0.6, decision="review", suggested_grade="very_good")
    submission.refresh_from_db()
    review.staff_decide(submission, decision="accept", by=staff(), grade="good")
    found = PriceRecommendation.objects.get(submission=submission)
    assert (found.grade, found.same_grade_only, found.typical_minor) == ("good", True, 700000)


def test_without_a_staff_grade_the_model_then_the_seller_count(
    client: Client, service: FakeService
) -> None:
    submission, _ = confirmed(client)
    SellSubmission.objects.filter(pk=submission.pk).update(declared_condition="fair")
    submission.refresh_from_db()
    review.staff_decide(submission, decision="accept", by=staff())
    assert PriceRecommendation.objects.get(submission=submission).grade == "fair"


def test_the_model_accepting_outside_shadow_mode_also_prices(
    client: Client, service: FakeService
) -> None:
    live_thresholds()
    submission, run = confirmed(client)
    sales(*[(7000, "excellent")] * 3)
    originality(client, run, suggested_grade="excellent")
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.ACCEPTED
    assert PriceRecommendation.objects.get(submission=submission).typical_minor == 700000


def test_no_price_before_acceptance(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    assert price(client, submission) is None
    review.staff_decide(submission, decision="decline", by=staff())
    assert price(client, submission) is None
    assert not PriceRecommendation.objects.exists()


def test_a_new_rules_version_takes_over(client: Client, service: FakeService) -> None:
    PriceAdjustmentRules.objects.create(
        version=2,
        effective_from=timezone.now() - timedelta(seconds=1),
        grade_bps={"new": 0, "excellent": 0, "very_good": 0, "good": 0, "fair": 0},
        completeness_bps={},
        min_sales=1,
        round_to_minor=100,
    )
    submission = accepted(client, (1234, "excellent"))
    found = PriceRecommendation.objects.get(submission=submission)
    assert found.adjustment_rules is not None and found.adjustment_rules.version == 2
    assert found.typical_minor == 123400


# ---------- staff set the price ----------


def test_staff_set_the_range(client: Client, service: FakeService) -> None:
    submission = accepted(client)
    found = PriceRecommendation.objects.get(submission=submission)

    services.staff_set(
        found, low_minor=500000, typical_minor=550000, high_minor=600000, by=staff(), note="Rare"
    )

    found.refresh_from_db()
    assert found.range_minor() == (500000, 550000, 600000)
    assert found.status == "insufficient_data"  # the computed result is kept
    body = price(client, submission)
    assert body["status"] == "ready" and body["set_by"] == "specialist"
    assert body["typical"] == money(5500)
    assert body["message"] == "Our pricing specialist set this range for your Chanel Classic Flap."
    assert "Rare" not in client.get(f"{SELL}{submission.pk}/status/").content.decode()
    event = AuditEvent.objects.get(object_id=str(found.pk), action__endswith="price_set_by_staff")
    assert event.changes == {"before": None, "after": [500000, 550000, 600000]}


def test_staff_range_must_be_in_order(client: Client, service: FakeService) -> None:
    found = PriceRecommendation.objects.get(submission=accepted(client))
    with pytest.raises(ValueError):
        services.staff_set(found, low_minor=3, typical_minor=2, high_minor=4, by=staff())


# ---------- what she receives ----------


def test_payout_preview(client: Client, service: FakeService) -> None:
    submission = accepted(client)
    url = f"{SELL}{submission.pk}/payout-preview/"
    response = client.get(url, {"price_minor": "760001"})
    assert response.status_code == 200
    body = response.json()
    assert body["fee_bps"] == 2500
    assert body["price"]["amount"] == 760001
    assert body["fee"]["amount"] == 190000  # 25% of 760,001 cents, rounded
    assert body["you_receive"]["amount"] == 570001
    for bad in ("", "abc", "99", "100000001", "-5"):
        refused = client.get(url, {"price_minor": bad})
        assert refused.status_code == 422, bad
        assert refused.json()["code"] == "price_not_valid"


def test_payout_preview_waits_for_acceptance(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    response = client.get(f"{SELL}{submission.pk}/payout-preview/", {"price_minor": "500000"})
    assert response.status_code == 409
    assert response.json()["code"] == "price_not_ready"


# ---------- the admin ----------


def test_reviewer_sets_a_price_in_the_admin(client: Client, service: FakeService) -> None:
    submission = accepted(client, (7000, "excellent"))
    found = PriceRecommendation.objects.get(submission=submission)
    pricer = make_staff("pricer@samwab.com", roles.REVIEWER)
    admin_login(client, pricer)

    listing = client.get("/admin/pricing/pricerecommendation/")
    assert listing.status_code == 200
    assert "Needs a price" in listing.content.decode()
    url = f"/admin/pricing/pricerecommendation/{found.pk}/change/"
    page = client.get(url)
    assert page.status_code == 200
    assert "Too few past sales (1 found)" in page.content.decode()

    wrong = client.post(url, {"low": "80", "typical": "70", "high": "90", "staff_note": ""})
    assert "Low must not be above typical" in wrong.content.decode()
    saved = client.post(
        url, {"low": "6900", "typical": "7200.50", "high": "7500", "staff_note": "Checked"}
    )
    assert saved.status_code == 302
    found.refresh_from_db()
    assert found.range_minor() == (690000, 720050, 750000)
    assert (found.staff_user, found.staff_note) == (pricer, "Checked")
    assert client.get("/admin/pricing/pricerecommendation/add/").status_code == 403


def test_intake_staff_only_look(client: Client, service: FakeService) -> None:
    found = PriceRecommendation.objects.get(submission=accepted(client))
    admin_login(client, make_staff("intake@samwab.com", roles.INTAKE_STAFF))
    url = f"/admin/pricing/pricerecommendation/{found.pk}/change/"
    assert client.get(url).status_code == 200
    client.post(url, {"low": "1", "typical": "2", "high": "3"})
    found.refresh_from_db()
    assert not found.staff_set


def test_rules_are_new_versions_never_edits(client: Client) -> None:
    from apps.users.accounts.models import User

    editor = make_staff("catalog@samwab.com", roles.CATALOG_EDITOR)
    admin_login(client, editor)
    first = rules_in_force()
    assert first is not None
    edit = client.post(f"/admin/pricing/priceadjustmentrules/{first.pk}/change/", {"min_sales": 9})
    assert edit.status_code == 403
    soon = (timezone.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    added = client.post(
        "/admin/pricing/priceadjustmentrules/add/",
        {
            "effective_from_0": soon[:10],
            "effective_from_1": soon[11:],
            "grade_bps": '{"new": 1000, "excellent": 0, "very_good": -500, "good": -1000, '
            '"fair": -2000}',
            "completeness_bps": '{"box": 200}',
            "window_days": "180",
            "min_sales": "4",
            "round_to_minor": "10000",
            "note": "Tighter",
        },
    )
    assert added.status_code == 302, added.content.decode()[:800]
    newest = PriceAdjustmentRules.objects.get(version=2)
    assert newest.created_by == User.objects.get(pk=editor.pk)
    assert rules_in_force() == first
    bad = client.post(
        "/admin/pricing/priceadjustmentrules/add/",
        {
            "effective_from_0": soon[:10],
            "effective_from_1": soon[11:],
            "grade_bps": '{"excellent": 0}',
            "completeness_bps": "{}",
            "window_days": "180",
            "min_sales": "4",
            "round_to_minor": "10000",
        },
    )
    assert bad.status_code == 200
    assert "Give a number for each grade" in bad.content.decode()


def test_the_review_page_confirms_the_grade(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    sales(*[(7000, "very_good")] * 3)
    SellSubmission.objects.filter(pk=submission.pk).update(declared_condition="excellent")
    admin_login(client, staff())
    url = f"/admin/submissions/bagtoreview/{submission.pk}/review/"
    page = client.get(url).content.decode()
    assert 'name="grade"' in page and "Seller said: Excellent" in page
    assert '<option value="excellent" selected>' in page
    done = client.post(url, {"decision": "accept", "grade": "very_good", "note": ""})
    assert done.status_code == 302
    found = PriceRecommendation.objects.get(submission=submission)
    assert (found.grade, found.typical_minor) == ("very_good", 700000)


def _numbers(value: object) -> set[int]:
    """Every whole number in a JSON body, however deep."""
    if isinstance(value, bool):
        return set()
    if isinstance(value, int):
        return {value}
    if isinstance(value, dict):
        return set().union(*(_numbers(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_numbers(item) for item in value))
    return set()
