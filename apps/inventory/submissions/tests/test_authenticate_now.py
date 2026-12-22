"""Build E64 (S15): "Authenticate now" for a bag already on sale."""

from typing import Any

import pytest
from django.core import mail
from django.test import Client

from apps.intelligence.ml.models import MlOutcome
from apps.inventory.pieces.enums import VerificationStatus
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService
from apps.inventory.submissions.tests.test_authenticate_first import (
    accepted,
    choose,
    status,
    step,
)
from apps.inventory.submissions.tests.test_going_live import agreement, list_it
from apps.platform.audit.models import AuditEvent
from apps.shop.listings.enums import ListingStatus
from apps.shop.listings.models import Listing

pytestmark = pytest.mark.django_db
__all__ = ["agreement"]  # the fixture, used by name


def live(client: Client, rule: str | None = "offered") -> SellSubmission:
    """Her bag listed now, to be authenticated before shipping."""
    submission = accepted(client, rule=rule)
    assert choose(client, submission, "before_shipping").status_code == 200
    assert list_it(client, submission).status_code == 200
    submission.refresh_from_db()
    return submission


def ask(client: Client, submission: SellSubmission) -> Any:
    client.force_login(submission.seller)
    return client.post(f"{SELL}{submission.pk}/authenticate-now/")


def listing_of(submission: SellSubmission) -> Listing:
    assert submission.piece_id is not None
    return Listing.objects.get(piece_id=submission.piece_id)


def buyer_label(submission: SellSubmission) -> str:
    label: str = (
        Client().get(f"/api/v1/listings/{listing_of(submission).pk}/").json()["verification_label"]
    )
    return label


def test_her_live_bag_can_be_authenticated_now_and_stays_on_sale(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission = live(client)
    assert status(client, submission)["authentication"]["can_authenticate_now"] is True

    response = ask(client, submission)

    assert response.status_code == 200, response.content
    auth = response.json()["authentication"]
    assert auth["can_authenticate_now"] is False
    assert auth["first_check"]["status"] == "requested"
    assert listing_of(submission).status == ListingStatus.LIVE
    assert buyer_label(submission) == "authenticated_before_it_ships"
    assert AuditEvent.objects.filter(action__endswith=".authenticate_now_asked").count() == 1
    from apps.shop.pricing.tests.test_pricing import staff
    from apps.users.accounts.tests.helpers import admin_login

    staff_client = Client()
    admin_login(staff_client, staff())
    page = staff_client.get(f"/admin/submissions/sellsubmission/{submission.pk}/change/")
    assert "asked with Authenticate now, while on sale" in page.content.decode()
    again = ask(client, submission)
    assert (again.status_code, again.json()["code"]) == (409, "authenticate_now_unavailable")


def test_a_pass_shows_on_her_listing(client: Client, service: FakeService, agreement: Any) -> None:
    submission = live(client)
    ask(client, submission)
    assert step(client, submission, step="sent", reference="LA-31B").status_code == 302
    mail.outbox.clear()

    assert step(client, submission, step="passed", reference="LA-31B").status_code == 302

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.LISTED
    piece = submission.piece
    assert piece is not None
    assert (piece.verification_status, piece.checked_with, piece.check_reference) == (
        VerificationStatus.VERIFIED,
        "LegitApp",
        "LA-31B",
    )
    assert buyer_label(submission) == "authenticated_by_legitapp"
    check = status(client, submission)["authentication"]["first_check"]
    assert check["message"] == (
        "LegitApp authenticated your bag. Your listing now shows “Authenticated by LegitApp”."
    )
    [email] = mail.outbox
    assert "now shows" in email.body and "List it when" not in email.body
    assert MlOutcome.objects.get(source="legitapp").authenticity == "authentic"


def test_a_fail_takes_it_off_sale(client: Client, service: FakeService, agreement: Any) -> None:
    submission = live(client)
    ask(client, submission)
    step(client, submission, step="sent", reference="LA-55C")
    mail.outbox.clear()

    assert step(client, submission, step="failed", reference="LA-55C").status_code == 302

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.DECLINED
    assert listing_of(submission).status == ListingStatus.WITHDRAWN
    body = status(client, submission)
    assert body["authentication"]["first_check"]["message"].endswith("so we’ve taken it off sale.")
    assert body["outcome"]["message"] == (
        "Your Chanel Classic Flap didn’t pass LegitApp’s authentication, so we’ve taken it off "
        "sale. If you think this is wrong, contact us."
    )
    [email] = mail.outbox
    assert "taken it off sale" in email.body
    assert MlOutcome.objects.get(source="legitapp").authenticity == "not_authentic"


def test_if_it_sold_meanwhile_a_fail_is_handled_before_shipping(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission = live(client)
    ask(client, submission)
    step(client, submission, step="sent", reference="LA-77D")
    Listing.objects.filter(pk=listing_of(submission).pk).update(status=ListingStatus.SOLD)

    page = step(client, submission, step="failed", reference="LA-77D")

    assert page.status_code == 200
    assert "no longer on sale" in page.content.decode()
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.LISTED


@pytest.mark.parametrize("rule", [None])
def test_not_for_a_design_that_doesnt_offer_it(
    client: Client, service: FakeService, agreement: Any, rule: str | None
) -> None:
    submission = live(client, rule=rule)
    assert status(client, submission)["authentication"]["can_authenticate_now"] is False
    refused = ask(client, submission)
    assert (refused.status_code, refused.json()["code"]) == (409, "authenticate_now_unavailable")


def test_not_once_it_is_off_sale(client: Client, service: FakeService, agreement: Any) -> None:
    submission = live(client)
    Listing.objects.filter(pk=listing_of(submission).pk).update(status=ListingStatus.WITHDRAWN)
    assert status(client, submission)["authentication"]["can_authenticate_now"] is False
    assert ask(client, submission).status_code == 409


def test_only_her_own_bag(client: Client, service: FakeService, agreement: Any) -> None:
    from apps.users.accounts.models import User

    submission = live(client)
    client.force_login(User.objects.create_user(email="someone@example.com", password=None))
    assert client.post(f"{SELL}{submission.pk}/authenticate-now/").status_code == 404
