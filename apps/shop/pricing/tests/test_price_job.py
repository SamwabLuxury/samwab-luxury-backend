"""Build E53: an accepted bag's range from the photo service's price job.

The ML team (17 Dec 2026): low / typical / high from eBay asking prices now
(``ebay_asking_v1``) or her own model; ``market_asking`` shown with its own label,
never as sales and never a past sale; ``specialist_check`` sends the bag to a pricing
specialist; our past sales (``comparables_v1``) when the job fails or is late.
"""

from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.test import Client
from django.utils import timezone

from apps.intelligence.ml.models import MlRun
from apps.inventory.catalog.models import ComparableSale
from apps.inventory.submissions import review
from apps.inventory.submissions.models import SellEmail, SellSubmission
from apps.inventory.submissions.tests.helpers import FakeService, post_result
from apps.inventory.submissions.tests.test_originality import confirmed
from apps.platform.audit.models import AuditEvent
from apps.shop.pricing import price_job
from apps.shop.pricing.models import PriceRecommendation, RecommendationStatus
from apps.shop.pricing.tests.test_pricing import money, price, sales, staff
from apps.users.accounts.tests.helpers import admin_login

pytestmark = pytest.mark.django_db

LABEL = "Listed on eBay now (asking prices, not sales)"


@pytest.fixture
def jobs_on(settings: Any, service: FakeService) -> FakeService:
    settings.ML_PRICE_JOBS = True
    return service


def accept(
    client: Client,
    commits: Any,
    grade: str = "excellent",
    past: tuple[tuple[int, str], ...] = (),
    private: tuple[str, ...] = (),
) -> SellSubmission:
    """Confirmed (with these past sales and private slots), then staff accept."""
    from apps.inventory.catalog.models import CaptureShot

    submission, _ = confirmed(client)
    sales(*past)
    CaptureShot.objects.filter(code__in=private).update(is_public=False)
    mail.outbox.clear()
    with commits(execute=True):
        review.staff_decide(submission, decision="accept", by=staff(), grade=grade)
    submission.refresh_from_db()
    return submission


def answer(client: Client, commits: Any, price: dict[str, Any] | None = None, **top: Any) -> Any:
    """The service's webhook for the price run: ``price`` is its ``"price"`` object."""
    run = MlRun.objects.get(step="price")
    result: dict[str, Any] = {
        "run_id": str(run.pk),
        "step": "price",
        "status": "done",
        "model_versions": {
            "price": "pc-2026-12-10",
            "embedder": "open_clip:Marqo/marqo-fashionSigLIP",
            "market_asking": "ebay-asking-0.1.0",
        },
        **top,
    }
    if price is not None:
        result["price"] = price
    with commits(execute=True):
        return post_result(client, result)


# The ML team's real shape (17 Dec 2026), with our own numbers.
EBAY: dict[str, Any] = {
    "status": "ok",
    "method": "ebay_asking_v1",
    "currency": "USD",
    "low_minor": 690000,
    "typical_minor": 740000,
    "high_minor": 810000,
    "suggested_lowest_minor": 690000,
    "adjustments": [],
    "market_asking": {
        "source": "ebay",
        "label": LABEL,
        "count": 34,
        "low_minor": 690000,
        "typical_minor": 740000,
        "high_minor": 810000,
        "condition": "excellent",
        "fetched_at": "2026-12-17T11:40:02+00:00",
    },
    "model_range": {
        "method": "gbm_quantile_catalog_v1",
        "low_minor": 650000,
        "typical_minor": 700000,
        "high_minor": 760000,
    },
    "specialist_check": False,
    "flags": [],
}
MODEL = {"low_minor": 650000, "typical_minor": 700000, "high_minor": 760000}


# ---------- sending ----------


def test_accepting_asks_the_price_service_and_waits(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission = accept(client, django_capture_on_commit_callbacks)

    [job] = [sent for sent in jobs_on.sent if sent["step"] == "price"]
    assert job["context"]["condition_grade"] == "excellent"
    assert job["context"]["claimed_model"] == "classic-flap-medium"
    assert job["context"]["training_consent"] is True
    assert "serial_code" not in job["context"]
    # She reads the material from the title when it is empty (build E53a).
    assert job["context"]["listing_title"].startswith("Chanel Classic Flap")
    found = PriceRecommendation.objects.get()
    assert (found.status, found.method, found.ml_run_id) == (
        RecommendationStatus.PENDING,
        "",
        MlRun.objects.get(step="price").pk,
    )
    assert price(client, submission) == {
        "status": "pending",
        "set_by": None,
        "low": None,
        "typical": None,
        "high": None,
        "message": "We're working out your price range. It takes a minute or two.",
        "reasons": [],
        "market_asking": None,
    }
    assert mail.outbox == []  # the "passed" email waits for her range


def test_only_public_photos_go_to_the_price_job(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    accept(client, django_capture_on_commit_callbacks, private=("heat_stamp",))

    [job] = [sent for sent in jobs_on.sent if sent["step"] == "price"]
    assert [image["slot"] for image in job["images"]] == ["front"]


def test_switched_off_means_past_sales_at_once(
    client: Client, service: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission = accept(client, django_capture_on_commit_callbacks, past=((7000, "excellent"),) * 3)

    assert not any(sent["step"] == "price" for sent in service.sent)
    assert price(client, submission)["set_by"] == "recent_sales"
    assert len(mail.outbox) == 1


def test_no_photo_service_means_past_sales_at_once(
    client: Client, jobs_on: FakeService, settings: Any, django_capture_on_commit_callbacks: Any
) -> None:
    submission, _ = confirmed(client)
    settings.ML_SERVICE_URL = ""
    review.staff_decide(submission, decision="accept", by=staff(), grade="excellent")

    assert PriceRecommendation.objects.get().method == "comparables_v1"
    assert not MlRun.objects.filter(step="price").exists()


# ---------- answers ----------


def test_an_ebay_range_is_shown_as_asking_prices(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission = accept(client, django_capture_on_commit_callbacks)

    assert answer(client, django_capture_on_commit_callbacks, price=EBAY).status_code == 200

    body = price(client, submission)
    assert body == {
        "status": "ready",
        "set_by": "market_asking",
        "low": money(6900),
        "typical": money(7400),
        "high": money(8100),
        "message": "Based on what sellers are asking for the Chanel Classic Flap in "
        "Excellent condition on eBay right now. These are asking prices, not sales.",
        "reasons": [],
        "market_asking": {"low": money(6900), "high": money(8100), "label": LABEL},
    }
    assert "sold" not in body["message"].lower()
    found = PriceRecommendation.objects.get()
    assert found.model_version == "pc-2026-12-10"
    assert found.model_range == MODEL
    assert found.market_asking == {**EBAY["market_asking"], "label": LABEL}
    assert not ComparableSale.objects.exists()  # asking prices never become past sales
    assert (
        AuditEvent.objects.filter(action="pricing.pricerecommendation.price_recommended").count()
        == 1
    )


def test_the_passed_email_comes_once_with_her_range(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    accept(client, django_capture_on_commit_callbacks)
    answer(client, django_capture_on_commit_callbacks, price=EBAY)
    answer(client, django_capture_on_commit_callbacks, price=EBAY)  # a repeat changes nothing

    [message] = mail.outbox
    assert message.subject == "Your Chanel Classic Flap passed our check"
    text = message.body
    assert "$6,900.00" in text and "Set your price" in text
    assert "These are asking prices, not sales." in text  # build E55: never "recent sales"
    assert "from recent sales" not in text
    assert SellEmail.objects.filter(kind="accepted").count() == 1


def test_her_model_alone_says_so(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission = accept(client, django_capture_on_commit_callbacks)
    answer(
        client,
        django_capture_on_commit_callbacks,
        price={
            "status": "ok",
            "method": "price_model_v1",
            "low_minor": 600000,
            "typical_minor": 650000,
            "high_minor": 700000,
            "flags": ["few_ebay_listings"],
        },
    )

    body = price(client, submission)
    assert (body["set_by"], body["market_asking"]) == ("price_model", None)
    assert body["message"] == (
        "Our pricing model's range for the Chanel Classic Flap in Excellent condition."
    )
    assert PriceRecommendation.objects.get().flags == ["few_ebay_listings"]


def test_prices_that_disagree_go_to_a_specialist(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission = accept(client, django_capture_on_commit_callbacks)
    answer(
        client,
        django_capture_on_commit_callbacks,
        price={
            **EBAY,
            "method": "gbm_quantile_catalog_v1",
            "low_minor": 650000,
            "typical_minor": 700000,
            "high_minor": 760000,
            "model_range": {},
            "specialist_check": True,
            "flags": ["ebay_far_from_model"],
        },
    )

    body = price(client, submission)
    assert body["status"] == "specialist"
    assert body["message"] == (
        "Prices for this bag vary a lot right now, so a pricing specialist will set your "
        "range; we'll show it here."
    )
    assert body["market_asking"]["label"] == LABEL
    found = PriceRecommendation.objects.get()
    assert found.status == RecommendationStatus.PRICES_DISAGREE
    assert found.range_minor() is None
    assert found.model_range == MODEL  # her model's range, for the specialist
    [message] = mail.outbox  # passed, without a range yet
    assert "Set your price" not in message.body

    from apps.shop.pricing import services

    with django_capture_on_commit_callbacks(execute=True):
        services.staff_set(
            found, low_minor=650000, typical_minor=700000, high_minor=760000, by=staff()
        )
    assert price(client, submission)["set_by"] == "specialist"
    assert mail.outbox[-1].subject == "Your price range is ready"


@pytest.mark.parametrize(
    ("top", "body", "flag"),
    [
        ({"status": "failed", "error": "ebay_unavailable"}, None, "price_job_failed"),
        ({}, {"status": "insufficient_data", "currency": "USD", "flags": []}, "price_job_no_range"),
        (
            {"low_minor": 690000, "typical_minor": 740000, "high_minor": 810000},
            None,
            "price_job_unreadable",
        ),
        ({}, {**EBAY, "status": None}, "price_job_unreadable"),
        ({}, {**EBAY, "low_minor": 900, "typical_minor": 800}, "price_job_unreadable"),
        ({}, {**EBAY, "currency": "EUR"}, "price_job_unreadable"),
        ({}, {**EBAY, "low_minor": True}, "price_job_unreadable"),
        ({}, {**EBAY, "method": ""}, "price_job_unreadable"),
    ],
)
def test_past_sales_take_over_when_the_answer_is_no_use(
    client: Client,
    jobs_on: FakeService,
    django_capture_on_commit_callbacks: Any,
    top: dict[str, Any],
    body: dict[str, Any] | None,
    flag: str,
) -> None:
    submission = accept(client, django_capture_on_commit_callbacks, past=((7000, "excellent"),) * 3)

    answer(client, django_capture_on_commit_callbacks, price=body, **top)

    response = price(client, submission)
    assert (response["status"], response["set_by"]) == ("ready", "recent_sales")
    found = PriceRecommendation.objects.get()
    assert (found.method, found.flags, found.grade) == ("comparables_v1", [flag], "excellent")
    assert len(mail.outbox) == 1


def test_past_sales_take_over_when_the_service_is_late(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    import time

    submission = accept(client, django_capture_on_commit_callbacks)  # no past sales
    assert price_job.settle_late(time.monotonic() + 30) == {"settled": 0, "left": 0}

    PriceRecommendation.objects.update(
        created_at=timezone.now() - price_job.PRICE_WAIT - timedelta(seconds=1)
    )
    with django_capture_on_commit_callbacks(execute=True):
        assert price_job.settle_late(time.monotonic() + 30) == {"settled": 1, "left": 0}

    body = price(client, submission)
    assert body["status"] == "specialist"
    assert body["message"].startswith("There aren't enough recent sales")
    assert PriceRecommendation.objects.get().flags == ["price_job_late"]
    assert len(mail.outbox) == 1

    answer(client, django_capture_on_commit_callbacks, price=EBAY)  # too late: nothing changes
    assert price(client, submission)["status"] == "specialist"
    assert len(mail.outbox) == 1


def test_the_late_job_stops_on_time(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    accept(client, django_capture_on_commit_callbacks)
    PriceRecommendation.objects.update(created_at=timezone.now() - timedelta(hours=1))

    assert price_job.settle_late(0) == {"settled": 0, "left": 1}


# ---------- reading ----------


def test_reading_takes_only_the_price_object() -> None:
    found = price_job.read({"run_id": "x", "price": EBAY})

    assert isinstance(found, dict) and found["status"] == RecommendationStatus.OK
    assert price_job.read(EBAY) == price_job.JOB_UNREADABLE  # never the top level
    assert price_job.read({"price": "not an object"}) == price_job.JOB_UNREADABLE
    assert price_job.read({}) == price_job.JOB_UNREADABLE
    too_dear = {"price": {**EBAY, "high_minor": 100_000_001}}
    assert price_job.read(too_dear) == price_job.JOB_UNREADABLE


def test_missing_fields_are_fine() -> None:
    """Fields may be missing when empty (no eBay range when too few listings)."""
    lean = {
        key: EBAY[key] for key in ("status", "method", "low_minor", "typical_minor", "high_minor")
    }

    found = price_job.read({"price": lean})

    assert isinstance(found, dict)
    assert (found["market_asking"], found["model_range"], found["flags"]) == ({}, {}, [])


def test_a_market_range_without_its_label_is_dropped() -> None:
    found = price_job.read({"price": {**EBAY, "market_asking": {"low_minor": 1, "high_minor": 2}}})

    assert isinstance(found, dict) and found["market_asking"] == {}


# ---------- the admin ----------


def test_staff_see_where_the_range_came_from(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    accept(client, django_capture_on_commit_callbacks)
    found = PriceRecommendation.objects.get()
    url = f"/admin/pricing/pricerecommendation/{found.pk}/change/"
    admin_login(client, staff())

    waiting = client.get(url).content.decode()
    assert "Waiting for the price service" in waiting

    answer(client, django_capture_on_commit_callbacks, price=EBAY)
    admin_login(client, staff())
    page = client.get(url).content.decode()
    assert "eBay asking prices now" in page
    assert LABEL in page and "34 listings, fetched 2026-12-17" in page
    assert "Its model: $6,500.00" in page


def test_staff_see_why_past_sales_or_a_specialist_took_over(
    client: Client, jobs_on: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    accept(client, django_capture_on_commit_callbacks)
    answer(client, django_capture_on_commit_callbacks, price={**EBAY, "specialist_check": True})
    found = PriceRecommendation.objects.get()
    url = f"/admin/pricing/pricerecommendation/{found.pk}/change/"
    admin_login(client, staff())

    assert "eBay and its model disagree by more than 35%" in client.get(url).content.decode()

    PriceRecommendation.objects.filter(pk=found.pk).update(
        status=RecommendationStatus.INSUFFICIENT_DATA,
        method="comparables_v1",
        flags=["price_job_late"],
    )
    page = client.get(url).content.decode()
    assert "the price service didn&#x27;t answer in time, so past sales were used" in page
