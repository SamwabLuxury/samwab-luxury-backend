"""Build E54c, from the live camera tests of 18 Dec 2026: a retake on an optional photo no
longer holds her up (and that photo goes nowhere), the code photo is marked for the photo
service, and its two new reasons reach her and staff."""

from typing import Any

import pytest
from django.contrib.admin.sites import site
from django.test import Client

from apps.intelligence.ml.models import MlRun
from apps.inventory.submissions.admin import SubmissionPhotoInline
from apps.inventory.submissions.enums import QualityStatus, SubmissionStatus
from apps.inventory.submissions.models import SubmissionPhoto
from apps.inventory.submissions.tests.helpers import (
    SELL,
    FakeService,
    draft,
    jpeg,
    photo_ok,
    photo_retake,
    post_result,
    quality_result,
)
from apps.inventory.submissions.tests.test_camera import checks_after, paired, shoot
from apps.inventory.submissions.tests.test_results_and_check import (
    ask,
    passed,
    photo_in,
    run_for,
)

pytestmark = pytest.mark.django_db


def status(client: Client, submission: Any) -> dict[str, Any]:
    client.force_login(submission.seller)
    body: dict[str, Any] = client.get(f"{SELL}{submission.pk}/status/").json()
    return body


def test_an_optional_photo_to_retake_doesnt_hold_up_the_check_and_is_left_out(
    client: Client, service: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    """The live test: "What came with it" kept failing and "Continue" stayed grey."""
    submission = draft()
    front = passed(client, submission, "front", "1111111111111111", (1, 1, 1))
    stamp = passed(client, submission, "heat_stamp", "2222222222222222", (2, 2, 2))
    box = photo_in(client, submission, "box", data=jpeg(colour=(3, 3, 3)))
    post_result(client, quality_result(str(run_for(box).pk), photo_retake(box.pk, "wrong_angle")))

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.DRAFT  # not "retake needed"
    body = status(client, submission)
    assert body["ready_to_check"] is True
    assert body["missing_slots"] == []
    assert next(s for s in body["slots"] if s["code"] == "box")["state"] == "retake"

    service.sent.clear()
    with django_capture_on_commit_callbacks(execute=True):
        response = ask(client, submission)

    assert response.status_code == 200, response.json()
    [job] = service.sent
    assert job["step"] == "identify"
    assert {image["photo_id"] for image in job["images"]} == {str(front.pk), str(stamp.pk)}


def test_a_needed_photo_to_retake_still_holds_up_the_check(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    passed(client, submission, "front", "1111111111111111", (1, 1, 1))
    bad = photo_in(client, submission, "heat_stamp", data=jpeg(colour=(2, 2, 2)))
    post_result(client, quality_result(str(run_for(bad).pk), photo_retake(bad.pk, "glare")))

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.RETAKE_NEEDED
    assert status(client, submission)["ready_to_check"] is False
    assert ask(client, submission).status_code == 422


def test_the_first_live_photo_is_marked_as_the_code_photo(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    key = paired(client, submission)
    checks_after(2, 3)
    assert shoot(key, "front").status_code == 201
    assert shoot(key, "heat_stamp", (30, 60, 200)).status_code == 201

    front, stamp = (
        SubmissionPhoto.objects.get(submission=submission, capture_shot__code=code)
        for code in ("front", "heat_stamp")
    )
    [first] = run_for(front).request["images"]
    [second] = run_for(stamp).request["images"]
    assert first["is_code_photo"] is True
    assert "is_code_photo" not in second
    assert front.capture_session is not None
    assert run_for(front).request["context"]["session_code"] == front.capture_session.code


def test_an_uploaded_photo_is_never_a_code_photo(client: Client, service: FakeService) -> None:
    submission = draft()
    photo = photo_in(client, submission, "front")
    [image] = run_for(photo).request["images"]
    assert "is_code_photo" not in image


@pytest.mark.parametrize(
    ("reason", "words"),
    [
        (
            "code_not_visible",
            "We can't see your session code in your front photo. Put the paper with the code "
            "next to the bag, in the picture, and take it again.",
        ),
        (
            "code_wrong",
            "The code in your front photo isn't this session's code. Write the code on your "
            "camera screen on the paper and take it again.",
        ),
    ],
)
def test_the_code_reasons_reach_her_in_words(
    client: Client, service: FakeService, reason: str, words: str
) -> None:
    submission = draft()
    photo = photo_in(client, submission, "front")
    post_result(client, quality_result(str(run_for(photo).pk), photo_retake(photo.pk, reason)))

    photo.refresh_from_db()
    assert (photo.quality_status, photo.quality_reason) == (QualityStatus.RETAKE, reason)
    front = next(s for s in status(client, submission)["slots"] if s["code"] == "front")
    assert front["photo"]["reason"] == reason
    assert front["photo"]["message"] == words


def test_staff_see_what_was_read_on_the_code_photo(client: Client, service: FakeService) -> None:
    submission = draft()
    photo = photo_in(client, submission, "front")
    inline = SubmissionPhotoInline(SubmissionPhoto, site)
    assert inline.session_code(photo) == "–"

    photo.quality_metrics = {"code_read": "HUUR", "code_match": True, "code_confidence": 0.94}
    assert inline.session_code(photo) == "Read “HUUR”: matches, 94% sure"
    photo.quality_metrics = {"code_read": None, "code_match": False, "code_confidence": 0.0}
    assert inline.session_code(photo) == "Read “nothing readable”: doesn't match, 0% sure"
    assert MlRun.objects.exists()


def test_staff_see_when_the_code_reader_was_unavailable(
    client: Client, service: FakeService
) -> None:
    """Build E57, the ML team (18 Dec): no ``code_*`` fields on a checked code photo means
    the code couldn't be checked; staff should be told, not shown a dash."""
    submission = draft()
    key = paired(client, submission)
    checks_after(2, 3)
    shoot(key, "front")
    shoot(key, "heat_stamp", (30, 60, 200))
    front, stamp = (
        SubmissionPhoto.objects.get(submission=submission, capture_shot__code=code)
        for code in ("front", "heat_stamp")
    )
    inline = SubmissionPhotoInline(SubmissionPhoto, site)

    assert inline.session_code(front) == "Checking…"
    # Her answer leaves the three fields out (empty values are left out, not sent as null).
    post_result(client, quality_result(str(run_for(front).pk), photo_ok(front.pk)))
    front.refresh_from_db()
    assert front.quality_metrics.get("code_match") is None
    assert inline.session_code(front) == (
        "Not checked: the code reader was unavailable. Look at the paper yourself."
    )
    assert inline.session_code(stamp) == "–"  # never asked of a photo without the code

    # A missing code_read is read as null.
    front.quality_metrics = {"code_match": False, "code_confidence": 0.1}
    assert inline.session_code(front) == "Read “nothing readable”: doesn't match, 10% sure"
