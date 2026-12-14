"""Build E50: a bag with no date code (Figma S3: "or tell us there isn't one").

Once she says the bag has none (`serial_not_found`), the date code photo is no longer needed:
it leaves the missing slots, and she can ask for the check without it.
"""

from typing import Any

import pytest
from django.test import Client

from apps.inventory.catalog.enums import Instrument, ShotKind
from apps.inventory.catalog.models import CaptureShot
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService, bags_protocol, draft
from apps.inventory.submissions.tests.test_results_and_check import passed

pytestmark = pytest.mark.django_db


def with_date_code() -> SellSubmission:
    CaptureShot.objects.create(
        protocol=bags_protocol(),
        code="date_code",
        name="Date code",
        kind=ShotKind.PHOTO,
        instrument=Instrument.PHONE,
        is_required=True,
        sort_order=4,
    )
    return draft()


def photographed_but_the_date_code(client: Client) -> SellSubmission:
    submission = with_date_code()
    passed(client, submission, "front", "1111111111111111", (10, 20, 30))
    passed(client, submission, "heat_stamp", "2222222222222222", (90, 20, 30))
    return submission


def status(client: Client, submission: SellSubmission) -> Any:
    return client.get(f"{SELL}{submission.pk}/status/").json()


def test_the_date_code_photo_is_needed_while_she_hasnt_said_otherwise(
    client: Client, service: FakeService
) -> None:
    submission = photographed_but_the_date_code(client)

    body = status(client, submission)
    assert body["missing_slots"] == ["date_code"]
    assert body["ready_to_check"] is False
    refused = client.post(f"{SELL}{submission.pk}/check/")
    assert refused.status_code == 422
    assert refused.json()["code"] == "required_shots_missing"


def test_no_date_code_lets_her_ask_for_the_check_without_it(
    client: Client, service: FakeService
) -> None:
    submission = photographed_but_the_date_code(client)

    changed = client.patch(
        f"{SELL}{submission.pk}/", {"serial_not_found": True}, content_type="application/json"
    )

    assert changed.status_code == 200
    body = status(client, submission)
    assert body["missing_slots"] == []
    assert body["ready_to_check"] is True
    date_code = next(slot for slot in body["slots"] if slot["code"] == "date_code")
    assert date_code["state"] == "missing"  # still there to add if she finds one
    assert client.post(f"{SELL}{submission.pk}/check/").status_code == 200


def test_other_needed_photos_stay_needed(client: Client, service: FakeService) -> None:
    submission = with_date_code()
    passed(client, submission, "front", "1111111111111111", (10, 20, 30))
    client.patch(
        f"{SELL}{submission.pk}/", {"serial_not_found": True}, content_type="application/json"
    )

    assert status(client, submission)["missing_slots"] == ["heat_stamp"]
