"""Build E55: authenticate first (the Figma's S10.5, S12, S15; the ML team, 17 Dec 2026).

The most copied designs must pass LegitApp before they are listed; others may choose to.
Staff send bags to LegitApp and record its verdict; a pass lists with "Authenticated by
LegitApp", a fail declines the bag.
"""

from typing import Any

import pytest
from django.core import mail
from django.test import Client

from apps.intelligence.ml.models import MlOutcome
from apps.inventory.catalog.models import ProductModel
from apps.inventory.pieces.enums import VerificationStatus
from apps.inventory.submissions import review
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.models import AuthenticateFirstRule, SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService
from apps.inventory.submissions.tests.test_going_live import agreement, list_it
from apps.inventory.submissions.tests.test_identification import checking, identified
from apps.inventory.submissions.tests.test_originality import originality
from apps.platform.audit.models import AuditEvent
from apps.shop.pricing.tests.test_pricing import staff
from apps.users.accounts.tests.helpers import admin_login

pytestmark = pytest.mark.django_db

__all__ = ["agreement"]  # the fixture, used by name

ROUTE = "authentication/"


def accepted(client: Client, rule: str | None = None) -> SellSubmission:
    """Her Chanel Classic Flap, accepted by staff; ``rule``: its design's rule first."""
    submission, _, run = checking(client)
    identified(client, run)
    if rule is not None:
        AuthenticateFirstRule.objects.create(
            product_model=ProductModel.objects.get(slug="classic-flap-medium"), mode=rule
        )
    client.force_login(submission.seller)
    confirmed = client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "classic-flap-medium"},
        content_type="application/json",
    )
    assert confirmed.status_code == 200
    from apps.intelligence.ml.models import MlRun

    originality(client, MlRun.objects.get(step="originality"))
    review.staff_decide(submission, decision="accept", by=staff(), grade="excellent")
    submission.refresh_from_db()
    return submission


def status(client: Client, submission: SellSubmission) -> dict[str, Any]:
    client.force_login(submission.seller)
    body: dict[str, Any] = client.get(f"{SELL}{submission.pk}/status/").json()
    return body


def choose(client: Client, submission: SellSubmission, route: str) -> Any:
    client.force_login(submission.seller)
    return client.post(
        f"{SELL}{submission.pk}/{ROUTE}", {"route": route}, content_type="application/json"
    )


def step(client: Client, submission: SellSubmission, **form: str) -> Any:
    """A step on the staff page; its emails go out as after a commit."""
    from django.test import TestCase

    admin_login(client, staff())
    url = f"/admin/submissions/sellsubmission/{submission.pk}/authenticate-first/"
    with TestCase.captureOnCommitCallbacks(execute=True):
        return client.post(url, {"reference": "", "note": "", **form})


# ---------- the rule ----------


def test_a_required_design_must_be_authenticated_first(
    client: Client, service: FakeService
) -> None:
    submission = accepted(client, rule="required")

    assert status(client, submission)["authentication"] == {
        "required": True,
        "why": "It passed our checks. The Chanel Classic Flap is among the most copied bags, "
        "so we always have it authenticated first.",
        "offered": True,
        "route": "",
        "first_check": None,
        "can_authenticate_now": False,
    }
    refused = choose(client, submission, "before_shipping")
    assert (refused.status_code, refused.json()["code"]) == (409, "authenticate_first_required")


def test_a_rule_changed_later_leaves_her_bag_alone(client: Client, service: FakeService) -> None:
    submission = accepted(client, rule="required")
    AuthenticateFirstRule.objects.update(is_active=False)

    assert status(client, submission)["authentication"]["required"] is True


def test_nothing_before_it_is_accepted(client: Client, service: FakeService) -> None:
    submission, _, _run = checking(client)

    assert status(client, submission)["authentication"] is None


def test_without_a_rule_it_is_not_available(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission = accepted(client)

    body = status(client, submission)["authentication"]
    assert (body["required"], body["offered"], body["why"]) == (False, False, None)
    refused = choose(client, submission, "authenticate_first")
    assert (refused.status_code, refused.json()["code"]) == (
        409,
        "authenticate_first_unavailable",
    )
    assert refused.json()["detail"].startswith("Authenticate first isn’t available")
    assert list_it(client, submission).status_code == 200  # list now
    submission.refresh_from_db()
    assert submission.authentication_route == "before_shipping"
    page = client.get(f"/api/v1/listings/{submission.listing_id}/").json()
    assert page["verification_label"] == "authenticated_before_it_ships"


def test_an_offered_design_may_choose_it(client: Client, service: FakeService) -> None:
    submission = accepted(client, rule="offered")

    response = choose(client, submission, "authenticate_first")

    assert response.status_code == 200
    body = response.json()["authentication"]
    assert (body["required"], body["offered"], body["route"]) == (
        False,
        True,
        "authenticate_first",
    )
    assert body["first_check"] == {
        "status": "requested",
        "message": "We’re sending your bag’s photos to LegitApp. We’ll email you the result.",
        "reference": None,
    }
    assert choose(client, submission, "before_shipping").status_code == 200  # not sent yet


# ---------- LegitApp ----------


def test_a_pass_lists_it_as_authenticated_by_legitapp(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission = accepted(client, rule="required")
    blocked = list_it(client, submission)
    assert (blocked.status_code, blocked.json()["code"]) == (409, "authentication_first_pending")

    choose(client, submission, "authenticate_first")
    assert step(client, submission, step="sent", reference="LA-77K2").status_code == 302
    assert status(client, submission)["authentication"]["first_check"]["status"] == (
        "with_legitapp"
    )
    locked = choose(client, submission, "before_shipping")
    assert (locked.status_code, locked.json()["code"]) == (409, "authentication_route_locked")

    mail.outbox.clear()
    assert step(client, submission, step="passed", reference="LA-77K2").status_code == 302

    check = status(client, submission)["authentication"]["first_check"]
    assert (check["status"], check["reference"]) == ("passed", "LA-77K2")
    [email] = mail.outbox
    assert email.subject == "Your Chanel Classic Flap is authenticated by LegitApp"
    [outcome] = MlOutcome.objects.filter(source="legitapp")
    assert (outcome.authenticity, outcome.note, outcome.step) == (
        "authentic",
        "LegitApp LA-77K2",
        "originality",
    )

    assert list_it(client, submission).status_code == 200
    submission.refresh_from_db()
    piece = submission.piece
    assert piece is not None
    assert (piece.verification_status, piece.checked_with, piece.check_reference) == (
        VerificationStatus.VERIFIED,
        "LegitApp",
        "LA-77K2",
    )
    page = client.get(f"/api/v1/listings/{submission.listing_id}/").json()
    assert page["verification_label"] == "authenticated_by_legitapp"
    assert MlOutcome.objects.filter(source="legitapp").count() == 1  # not sent twice


def test_a_fail_declines_it(client: Client, service: FakeService, agreement: Any) -> None:
    submission = accepted(client, rule="required")
    choose(client, submission, "authenticate_first")
    step(client, submission, step="sent", reference="LA-90Q1")
    mail.outbox.clear()

    step(client, submission, step="failed", reference="LA-90Q1")

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.DECLINED
    body = status(client, submission)
    assert body["outcome"]["decision"] == "declined"
    assert body["outcome"]["message"].startswith(
        "Your Chanel Classic Flap didn’t pass LegitApp’s authentication"
    )
    assert body["authentication"]["first_check"]["status"] == "failed"
    [email] = mail.outbox
    assert email.subject == "The result of LegitApp’s check on your Chanel Classic Flap"
    assert "didn" in email.body and "LA-90Q1" in email.body
    assert MlOutcome.objects.get(source="legitapp").authenticity == "not_authentic"
    refused = list_it(client, submission)
    assert (refused.status_code, refused.json()["code"]) == (409, "not_ready_to_list")


def test_steps_come_in_order(client: Client, service: FakeService) -> None:
    submission = accepted(client, rule="required")

    out_of_order = step(client, submission, step="passed", reference="LA-1")
    no_case = step(client, submission, step="sent", reference="")

    assert out_of_order.status_code == 200
    assert "Not at that step" in out_of_order.content.decode()
    choose(client, submission, "authenticate_first")
    assert "Add LegitApp’s case ID." in step(client, submission, step="sent").content.decode()
    assert no_case.status_code == 200
    submission.refresh_from_db()
    assert submission.first_check_status == "requested"


# ---------- our team's mark ----------


def test_staff_can_require_it_for_one_bag(client: Client, service: FakeService) -> None:
    submission = accepted(client)

    step(client, submission, step="require", note="Stitching looks off in photo 9")

    body = status(client, submission)["authentication"]
    assert body["required"] is True
    assert body["why"] == (
        "It passed our checks. Our team would like an independent authenticator to see it "
        "before it’s listed."
    )
    submission.refresh_from_db()
    assert submission.authenticate_first_note == "Stitching looks off in photo 9"
    assert AuditEvent.objects.filter(action__endswith="authenticate_first_marked").exists()

    step(client, submission, step="not_required")
    assert status(client, submission)["authentication"]["required"] is False


def test_the_bag_page_shows_where_it_stands(client: Client, service: FakeService) -> None:
    submission = accepted(client, rule="required")
    admin_login(client, staff())

    page = client.get(f"/admin/submissions/sellsubmission/{submission.pk}/change/")

    text = page.content.decode()
    assert "Required (Its design is on the authenticate-first list)" in text
    assert "Record a step" in text
    form = client.get(f"/admin/submissions/sellsubmission/{submission.pk}/authenticate-first/")
    assert form.status_code == 200
    assert "Sent to LegitApp (add the case ID)" in form.content.decode()


def test_staff_edit_the_list(client: Client, service: FakeService) -> None:
    accepted(client)
    admin_login(client, staff())

    page = client.get("/admin/submissions/authenticatefirstrule/add/")

    assert page.status_code == 200


def test_the_starting_list_comes_from_the_catalog() -> None:
    from importlib import import_module

    from django.apps import apps as registry

    from apps.inventory.catalog.tests.helpers import make_brand, make_product_model

    hermes, chanel = make_brand("Hermès", slug="hermes"), make_brand("Chanel", slug="chanel")
    birkin = make_product_model("Birkin 30", brand=hermes)
    make_product_model("Evelyne", brand=hermes, category=birkin.category)
    flap = make_product_model("Classic Flap Jumbo", brand=chanel, category=birkin.category)
    migration = import_module("apps.inventory.submissions.migrations.0005_authenticate_first")

    migration.add_starting_list(registry, None)

    assert set(AuthenticateFirstRule.objects.values_list("product_model", flat=True)) == {
        birkin.pk,
        flap.pk,
    }
    assert set(AuthenticateFirstRule.objects.values_list("mode", flat=True)) == {"required"}
