"""Build E71: the ML team's sell-flow fixes (24 Dec 2026)."""

import json
from typing import Any

import pytest
from django.test import Client

from apps.intelligence.ml.models import MlOutcome, MlRun, OriginalityAssessment
from apps.inventory.catalog.models import Brand, ProductModel
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService, bags
from apps.inventory.submissions.tests.test_figma_small_items import type_model
from apps.inventory.submissions.tests.test_identification import checking, identified
from apps.inventory.submissions.tests.test_originality import originality

pytestmark = pytest.mark.django_db

INTERNAL = ("source", "decided_by", "second_opinion", "model_versions", "photo_reader")


def status(client: Client, submission: SellSubmission) -> dict[str, Any]:
    response = client.get(f"{SELL}{submission.pk}/status/")
    assert response.status_code == 200
    text = response.content.decode()
    for word in INTERNAL:  # how the service decided stays with staff
        assert word not in text, word
    found: dict[str, Any] = json.loads(text)["identification"]
    return found


def suggestion(brand: str) -> dict[str, Any]:
    return {
        "decided_brand": brand,
        "decided_by": "photo_reader",
        "second_opinion": {"brand": brand, "agrees": True},
    }


def test_the_brand_is_filled_in_even_when_no_model_matched(
    client: Client, service: FakeService
) -> None:
    submission, _, run = checking(client)
    identified(client, run, candidates=[], claimed_rank=None, brand_suggestion=suggestion("chanel"))

    found = status(client, submission)
    assert found["candidates"] == []
    assert found["suggested_brand"] == {"slug": "chanel", "name": "Chanel"}
    assert found["needs_confirmation"] is True


def test_the_services_dior_is_our_christian_dior_both_ways(
    client: Client, service: FakeService
) -> None:
    ours = Brand.objects.create(slug="christian-dior", name="Christian Dior")
    ProductModel.objects.create(brand=ours, category=bags(), slug="lady-dior", name="Lady Dior")
    submission, _, run = checking(client)
    identified(
        client,
        run,
        candidates=[
            {"brand": "dior", "product_model": "lady-dior", "similarity": 0.8, "source": "photos"}
        ],
        brand_suggestion=suggestion("dior"),
    )

    found = status(client, submission)
    assert found["candidates"] == [
        {
            "brand": {"slug": "christian-dior", "name": "Christian Dior"},
            "product_model": {"slug": "lady-dior", "name": "Lady Dior"},
        }
    ]
    assert found["suggested_brand"]["slug"] == "christian-dior"

    confirm = client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "christian-dior", "product_model": "lady-dior"},
        content_type="application/json",
    )
    assert confirm.status_code == 200, confirm.content
    job = MlRun.objects.get(step="originality").request
    assert job["context"]["claimed_brand"] == "dior"  # the service's own slug
    truth = MlOutcome.objects.get(step="identify")
    assert (truth.source, truth.brand, truth.model) == ("seller_confirmed", "dior", "lady-dior")


def test_an_unknown_decided_brand_falls_back_to_the_first_candidate(
    client: Client, service: FakeService
) -> None:
    submission, _, run = checking(client)
    identified(client, run, brand_suggestion=suggestion("no-such-house"))
    assert status(client, submission)["suggested_brand"] == {"slug": "chanel", "name": "Chanel"}


def test_a_typed_model_still_gets_the_originality_check_on_its_brand(
    client: Client, service: FakeService
) -> None:
    submission, _, run = checking(client)
    identified(client, run, candidates=[], brand_suggestion=suggestion("chanel"))

    assert type_model(client, submission, typed_model="Coco Handle").json()["status"] == "in_review"

    check = MlRun.objects.get(step="originality")
    assert check.request["context"]["claimed_brand"] == "chanel"
    assert check.request["context"]["claimed_model"] is None
    truth = MlOutcome.objects.get(step="identify")
    assert (truth.source, truth.brand, truth.model) == ("seller_confirmed", "chanel", "")
    assert "Coco Handle" in truth.note

    # Its reading is kept for the specialist; the bag stays with them.
    assert originality(client, check).status_code == 200
    submission.refresh_from_db()
    assert submission.status == "in_review"
    assert OriginalityAssessment.objects.filter(submission=submission).exists()


def test_opening_the_sell_flow_wakes_the_photo_service(
    client: Client, service: FakeService
) -> None:
    response = client.post("/api/v1/sell/wake/")
    assert response.status_code == 204
    assert service.pings and service.pings[-1].endswith("/health")
    assert service.sent == []  # a plain GET /health, nothing signed


def test_staff_see_which_bag_the_photos_point_to_and_how_it_was_decided(
    client: Client, service: FakeService
) -> None:
    """Build E72: what sellers never see, the review page shows staff."""
    from apps.inventory.submissions.tests.helpers import chanel_flap
    from apps.inventory.submissions.tests.test_originality import reviewer
    from apps.users.accounts.tests.helpers import admin_login

    submission, _, run = checking(client)
    flap = chanel_flap().slug
    identified(
        client,
        run,
        candidates=[
            {
                "brand": "chanel",
                "product_model": flap,
                "similarity": 0.83,
                "source": "photos",
            },
            {
                "brand": "coach",
                "product_model": "aria",
                "similarity": 0.41,
                "source": "photo_reader",
            },
        ],
        brand_suggestion=suggestion("chanel"),
        model_versions={"embedder": "dinov2-small"},
    )
    seller_view = status(client, submission)  # the seller still sees none of it
    assert len(seller_view["candidates"]) == 1

    admin_login(client, reviewer())
    page = client.get(f"/admin/submissions/bagtoreview/{submission.pk}/review/").content.decode()
    assert "Which bag the photos point to (staff only)" in page
    assert "decided by photo_reader" in page
    assert "Second opinion:" in page and "agrees" in page
    assert f"chanel / {flap}" in page and "83%" in page and "photos" in page
    assert "coach / aria" in page and "not in our catalog" in page and "photo_reader" in page
    assert "dinov2-small" in page
