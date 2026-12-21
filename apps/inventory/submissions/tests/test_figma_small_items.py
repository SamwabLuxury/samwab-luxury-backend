"""Build E62: the Figma's small sell items: "Extra strap" (S7), typing a model that isn't in
our list (S8), and "Let buyers make offers" (S11)."""

from typing import Any

import pytest
from django.test import Client

from apps.inventory.catalog.models import ProductModel
from apps.inventory.submissions import review
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.exceptions import ReviewDesignNeededError
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService, chanel_flap
from apps.inventory.submissions.tests.test_going_live import accepted, list_it
from apps.inventory.submissions.tests.test_identification import checking, identified
from apps.inventory.submissions.tests.test_originality import reviewer
from apps.shop.listings.models import Listing

pytestmark = pytest.mark.django_db


@pytest.fixture
def agreement() -> Any:
    from apps.users.legal.enums import DocumentKind
    from apps.users.legal.tests.helpers import publish

    return publish(DocumentKind.CONSIGNMENT_AGREEMENT, version="1.0")


# ---------- S7: Extra strap ----------


def test_an_extra_strap_is_something_a_bag_can_come_with(
    client: Client, service: FakeService
) -> None:
    submission, _, _ = checking(client)
    SellSubmission.objects.filter(pk=submission.pk).update(status=SubmissionStatus.DRAFT)
    response = client.patch(
        f"{SELL}{submission.pk}/",
        data={"completeness": ["dust_bag", "extra_strap"]},
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["completeness"] == ["dust_bag", "extra_strap"]


# ---------- S8: a model that isn't in our list ----------


def type_model(client: Client, submission: SellSubmission, **body: Any) -> Any:
    return client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", **body},
        content_type="application/json",
    )


def test_she_types_the_model_and_a_specialist_reviews_it(
    client: Client, service: FakeService
) -> None:
    submission, _, run = checking(client)
    identified(client, run)

    response = type_model(client, submission, typed_model="  Coco   Handle  small ")

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "in_review"
    assert body["identification"]["typed_model"] == "Coco Handle small"
    assert body["identification"]["needs_confirmation"] is False
    assert body["identification"]["confirmed"] is None
    submission.refresh_from_db()
    assert submission.confirmed_brand == chanel_flap().brand
    assert submission.confirmed_product_model is None


def test_one_or_the_other(client: Client, service: FakeService) -> None:
    submission, _, run = checking(client)
    identified(client, run)
    both = type_model(
        client, submission, product_model="classic-flap-medium", typed_model="Coco Handle"
    )
    neither = type_model(client, submission)
    assert both.status_code == 400 and neither.status_code == 400


def test_staff_must_choose_the_design_to_accept(client: Client, service: FakeService) -> None:
    submission, _, run = checking(client)
    identified(client, run)
    type_model(client, submission, typed_model="Coco Handle")
    coco = ProductModel.objects.create(
        brand=chanel_flap().brand,
        category=chanel_flap().category,
        slug="coco-handle",
        name="Coco Handle",
    )

    staff = reviewer()
    with pytest.raises(ReviewDesignNeededError):
        review.staff_decide(submission, decision="accept", by=staff)
    review.staff_decide(submission, decision="accept", by=staff, design=coco)

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.ACCEPTED
    assert submission.confirmed_product_model == coco
    assert submission.typed_model_name == "Coco Handle"  # what she typed is kept


def test_staff_can_decline_without_a_design(client: Client, service: FakeService) -> None:
    submission, _, run = checking(client)
    identified(client, run)
    type_model(client, submission, typed_model="Coco Handle")
    review.staff_decide(submission, decision="decline", by=reviewer())
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.DECLINED


def test_the_review_page_shows_what_she_typed_and_asks_for_the_design(
    client: Client, service: FakeService
) -> None:
    submission, _, run = checking(client)
    identified(client, run)
    type_model(client, submission, typed_model="Coco Handle")
    from apps.users.accounts.tests.helpers import admin_login

    admin_login(client, reviewer())
    url = f"/admin/submissions/bagtoreview/{submission.pk}/review/"

    page = client.get(url).content.decode()
    assert "she typed" in page and "Coco Handle" in page
    assert 'name="design"' in page

    refused = client.post(url, {"decision": "accept"}).content.decode()
    assert "Choose the bag" in refused

    accepted_now = client.post(
        url, {"decision": "accept", "design": str(chanel_flap().pk), "grade": "excellent"}
    )
    assert accepted_now.status_code == 302
    submission.refresh_from_db()
    assert submission.confirmed_product_model == chanel_flap()


# ---------- S11: Let buyers make offers ----------


def test_offers_are_on_unless_she_turns_them_off(
    client: Client, service: FakeService, agreement: Any
) -> None:
    first = accepted(client)
    assert list_it(client, first).status_code == 200
    assert (
        Listing.objects.get(piece=SellSubmission.objects.get(pk=first.pk).piece).takes_offers
        is True
    )


def test_buy_at_my_price_only(client: Client, service: FakeService, agreement: Any) -> None:
    submission = accepted(client)

    response = list_it(client, submission, takes_offers=False)

    assert response.status_code == 200, response.content
    listing = Listing.objects.get(piece=SellSubmission.objects.get(pk=submission.pk).piece)
    assert listing.takes_offers is False
    from apps.shop.offers import services as offers

    assert offers.takes_offers(listing) is False
    buyer_view = Client().get(f"/api/v1/listings/{listing.pk}/").json()
    assert buyer_view["offers"]["accepted"] is False
