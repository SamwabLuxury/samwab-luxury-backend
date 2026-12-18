"""Build E54: the live Samwab camera (the Figma's S3.1-S4.4, agreed on a call 14 Dec).

A session (30 minutes, one phone, paired by a QR link), the code on paper in her first
photo, two random pose checks, a stamp on each photo, and, with live photos only
switched on, no uploads and no check without them.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.intelligence.ml.models import MlRun
from apps.inventory.submissions import camera
from apps.inventory.submissions.models import (
    CapturePoseCheck,
    CaptureSession,
    SellSubmission,
    SubmissionPhoto,
)
from apps.inventory.submissions.tests.helpers import (
    SELL,
    FakeService,
    draft,
    jpeg,
    photo_ok,
    post_result,
    quality_result,
    seller,
)
from apps.platform.audit.models import AuditEvent
from apps.shop.pricing.tests.test_pricing import staff
from apps.users.accounts.tests.helpers import admin_login

pytestmark = pytest.mark.django_db

PHONE = "/api/v1/sell/camera/"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15"


def start(client: Client, submission: SellSubmission) -> dict[str, Any]:
    client.force_login(submission.seller)
    response = client.post(f"{SELL}{submission.pk}/camera/")
    assert response.status_code == 201, response.json()
    body: dict[str, Any] = response.json()
    return body


def monitor(client: Client, submission: SellSubmission) -> dict[str, Any]:
    client.force_login(submission.seller)
    body: dict[str, Any] = client.get(f"{SELL}{submission.pk}/camera/").json()
    return body


def pair(token: str, agent: str = IPHONE) -> Any:
    return Client().post(
        f"{PHONE}pair/", {"token": token}, content_type="application/json", HTTP_USER_AGENT=agent
    )


def paired(client: Client, submission: SellSubmission) -> str:
    """A session with her phone paired: the camera key."""
    response = pair(start(client, submission)["pair_token"])
    assert response.status_code == 200, response.json()
    return str(response.json()["camera_key"])


def phone(key: str) -> Any:
    return Client().get(PHONE, HTTP_X_CAMERA_KEY=key)


def shoot(key: str, slot: str, colour: tuple[int, int, int] = (120, 80, 40)) -> Any:
    file = SimpleUploadedFile("live.jpg", jpeg(colour=colour), "image/jpeg")
    return Client().post(f"{PHONE}photos/", {"slot": slot, "photo": file}, HTTP_X_CAMERA_KEY=key)


def pose(key: str) -> Any:
    file = SimpleUploadedFile("check.jpg", jpeg(colour=(10, 200, 90)), "image/jpeg")
    return Client().post(f"{PHONE}checks/", {"photo": file}, HTTP_X_CAMERA_KEY=key)


def checks_after(*counts: int) -> None:
    """Put the random checks after these photo counts (they are random otherwise)."""
    for check, count in zip(CapturePoseCheck.objects.order_by("number"), counts, strict=True):
        check.after_photos = count
        check.save()


# ---------- starting, on her computer ----------


def test_starting_a_session_gives_a_code_and_a_one_time_link(
    client: Client, service: FakeService, settings: Any
) -> None:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    submission = draft()

    body = start(client, submission)

    session = CaptureSession.objects.get()
    assert len(body["code"]) == 4 and set(body["code"]) <= set(camera.CODE_ALPHABET)
    assert body["pair_url"] == f"https://samwabluxury.com/sell/camera/{body['pair_token']}"
    assert session.pair_token_hash != body["pair_token"]  # only a hash is kept
    assert body["pair_token"] not in str(CaptureSession.objects.values().get())
    assert (body["state"], body["device"], body["photos_taken"]) == ("waiting", None, 0)
    assert 1790 <= body["seconds_left"] <= 1800
    assert (body["slots_done"], body["slots_total"]) == (0, 3)
    assert body["checks"] == [
        {"number": 1, "status": "waiting", "prompt": None},
        {"number": 2, "status": "waiting", "prompt": None},
    ]
    poses = list(CapturePoseCheck.objects.values_list("pose", "after_photos"))
    assert len({name for name, _ in poses}) == 2  # two different poses
    assert all(1 <= after < 4 for _, after in poses)  # never before the code photo
    assert AuditEvent.objects.filter(action__endswith="camera_session_started").count() == 1


def test_a_new_session_ends_the_open_one(client: Client, service: FakeService) -> None:
    submission = draft()
    first = start(client, submission)
    second = start(client, submission)

    assert first["code"] and second["state"] == "waiting"
    assert CaptureSession.objects.filter(ended_at__isnull=True).count() == 1
    assert pair(first["pair_token"]).json()["code"] == "camera_session_over"


def test_only_her_own_bag(client: Client, service: FakeService) -> None:
    submission = draft()
    client.force_login(seller("someone@example.com"))

    assert client.post(f"{SELL}{submission.pk}/camera/").status_code == 404
    assert Client().post(f"{SELL}{submission.pk}/camera/").status_code == 401


def test_no_session_yet(client: Client, service: FakeService) -> None:
    body = monitor(client, draft())

    assert (body["state"], body["code"], body["latest"], body["checks"]) == ("none", None, None, [])


# ---------- pairing her phone ----------


def test_her_phone_becomes_the_camera_once(client: Client, service: FakeService) -> None:
    submission = draft()
    token = start(client, submission)["pair_token"]

    response = pair(token)

    assert response.status_code == 200
    body = response.json()
    assert body["submission_id"] == str(submission.pk)
    assert (body["first_slot"], body["code_photo_taken"], body["check"]) == ("front", False, None)
    assert [slot["code"] for slot in body["slots"]] == ["front", "heat_stamp", "box"]
    session = CaptureSession.objects.get()
    assert session.camera_key_hash != body["camera_key"]
    assert monitor(client, submission)["state"] == "connected"
    assert monitor(client, submission)["device"] == "iPhone"
    again = pair(token, agent="Android")
    assert (again.status_code, again.json()["code"]) == (409, "camera_already_paired")


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        (None, 404, "camera_link_invalid"),
        ({"expires_at": timezone.now() - timedelta(seconds=1)}, 410, "camera_session_over"),
        ({"ended_at": timezone.now()}, 410, "camera_session_over"),
    ],
)
def test_a_link_that_cannot_pair(
    client: Client, service: FakeService, change: dict[str, Any] | None, status: int, code: str
) -> None:
    token = start(client, draft())["pair_token"]
    if change is None:
        token = "not-the-token"  # noqa: S105 (a wrong value)
    else:
        CaptureSession.objects.update(**change)

    response = pair(token)

    assert (response.status_code, response.json()["code"]) == (status, code)


def test_a_phone_that_stops_asking_shows_as_asleep(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)
    CaptureSession.objects.update(last_seen_at=timezone.now() - timedelta(seconds=31))

    assert monitor(client, submission)["state"] == "asleep"
    assert phone(key).status_code == 200  # it wakes up
    assert monitor(client, submission)["state"] == "connected"


# ---------- reconnecting (build E54b) ----------


def reconnect(client: Client, submission: SellSubmission) -> Any:
    client.force_login(submission.seller)
    return client.post(f"{SELL}{submission.pk}/camera/reconnect/")


def test_a_phone_that_went_to_sleep_reconnects_to_the_same_session(
    client: Client, service: FakeService, settings: Any
) -> None:
    """The first live test (18 Dec): her phone left the camera, and nothing could bring it back."""
    settings.FRONTEND_URL = "https://samwabluxury.com"
    submission = draft()
    old_key = paired(client, submission)
    checks_after(2, 3)
    assert shoot(old_key, "front").status_code == 201
    session = CaptureSession.objects.get()
    CaptureSession.objects.filter(pk=session.pk).update(
        last_seen_at=timezone.now() - timedelta(minutes=2)
    )
    assert monitor(client, submission)["state"] == "asleep"

    response = reconnect(client, submission)

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["pair_url"] == f"https://samwabluxury.com/sell/camera/{body['pair_token']}"
    assert (body["state"], body["code"], body["photos_taken"]) == ("waiting", session.code, 1)
    assert CaptureSession.objects.count() == 1  # the same session goes on
    assert phone(old_key).status_code == 403  # the old phone is no longer the camera
    assert phone(old_key).json()["code"] == "camera_key_invalid"

    again = pair(body["pair_token"])
    assert again.status_code == 200, again.json()
    new_key = again.json()["camera_key"]
    view = phone(new_key).json()
    assert (view["code"], view["code_photo_taken"], view["photos_taken"]) == (
        session.code,
        True,
        1,
    )
    second = shoot(new_key, "heat_stamp", (30, 60, 200))
    assert second.status_code == 201, second.json()  # no code photo again
    assert monitor(client, submission)["state"] == "connected"
    assert AuditEvent.objects.filter(action__endswith="camera_reconnect_link").count() == 1


def test_reconnecting_gives_a_new_link_each_time_and_the_old_one_stops(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    first = start(client, submission)["pair_token"]
    second = reconnect(client, submission).json()["pair_token"]
    assert second != first
    assert pair(first).json()["code"] == "camera_link_invalid"
    assert pair(second).status_code == 200


def test_nothing_to_reconnect_without_an_open_session(client: Client, service: FakeService) -> None:
    submission = draft()
    assert reconnect(client, submission).json()["code"] == "camera_session_not_open"
    start(client, submission)
    client.post(f"{SELL}{submission.pk}/camera/end/")
    response = reconnect(client, submission)
    assert (response.status_code, response.json()["code"]) == (409, "camera_session_not_open")

    start(client, submission)
    CaptureSession.objects.filter(ended_at__isnull=True).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert reconnect(client, submission).json()["code"] == "camera_session_not_open"


def test_only_she_can_reconnect_her_bag(client: Client, service: FakeService) -> None:
    submission = draft()
    start(client, submission)
    client.force_login(seller("someone@example.com"))
    assert client.post(f"{SELL}{submission.pk}/camera/reconnect/").status_code == 404


def test_without_a_valid_key_the_phone_can_do_nothing(service: FakeService) -> None:
    for key in ("", "wrong"):
        response = phone(key)
        assert (response.status_code, response.json()["code"]) == (403, "camera_key_invalid")
        assert shoot(key, "front").status_code == 403


# ---------- shooting ----------


def test_the_first_photo_is_the_code_photo(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)

    refused = shoot(key, "heat_stamp")
    assert (refused.status_code, refused.json()["code"]) == (409, "code_photo_first")
    assert refused.json()["detail"].startswith("Start with the first photo")

    response = shoot(key, "front")
    assert response.status_code == 201, response.json()
    session = CaptureSession.objects.get()
    photo = SubmissionPhoto.objects.get()
    assert (session.photos_taken, session.code_photo_id) == (1, photo.pk)
    assert photo.capture_session_id == session.pk and photo.taken_at is not None
    assert response.json()["photo"]["stamp"] == photo.stamp
    assert photo.stamp.startswith(f"{session.code} · ") and photo.stamp.endswith("SAMWAB CAMERA")
    context = MlRun.objects.get(step="quality").request["context"]
    assert (context["session_code"], context["live_capture"]) == (session.code, True)


def test_the_stamp_is_in_chicago_time() -> None:
    at = datetime(2026, 12, 12, 20, 7, tzinfo=UTC)

    assert camera.stamp("7K4Q", at) == "7K4Q · 12 DEC 14:07 · SAMWAB CAMERA"


def test_her_computer_shows_the_latest_photo(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)
    shoot(key, "front")

    body = monitor(client, submission)

    assert body["photos_taken"] == 1 and body["slots_done"] == 1
    assert body["latest"]["slot"] == "front"
    assert body["latest"]["stamp"] == SubmissionPhoto.objects.get().stamp


# ---------- random checks ----------


def test_a_random_check_comes_before_the_next_photo(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)
    checks_after(1, 2)
    shoot(key, "front")

    check = phone(key).json()["check"]
    assert check is not None and check["number"] == 1 and check["seconds"] == 20
    assert check["prompt"] == CapturePoseCheck.objects.get(number=1).prompt
    blocked = shoot(key, "heat_stamp")
    assert (blocked.status_code, blocked.json()["code"]) == (409, "pose_check_due")
    assert monitor(client, submission)["checks"][0] == {
        "number": 1,
        "status": "asked",
        "prompt": None,  # never on her computer
    }

    done = pose(key)
    assert done.status_code == 201, done.json()
    first = CapturePoseCheck.objects.get(number=1)
    assert first.status == "done" and first.file and len(first.sha256) == 64
    assert done.json()["check"] is None
    assert shoot(key, "heat_stamp").status_code == 201
    assert phone(key).json()["check"]["number"] == 2


def test_a_late_check_is_asked_again_with_a_new_pose(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)
    checks_after(1, 3)
    shoot(key, "front")
    phone(key)
    before = CapturePoseCheck.objects.get(number=1)
    CapturePoseCheck.objects.filter(pk=before.pk).update(
        asked_at=timezone.now() - camera.POSE_GRACE - timedelta(seconds=1)
    )

    late = pose(key)

    assert (late.status_code, late.json()["code"]) == (409, "pose_check_missed")
    after = CapturePoseCheck.objects.get(number=1)
    assert (after.status, after.missed, after.file.name) == ("waiting", 1, "")
    assert after.pose != before.pose
    assert after.pose != CapturePoseCheck.objects.get(number=2).pose
    assert phone(key).json()["check"]["prompt"] == after.prompt  # asked again now
    assert pose(key).status_code == 201


def test_a_check_whose_time_ran_out_gets_a_new_pose_on_her_phone(
    client: Client, service: FakeService
) -> None:
    """Build E54a: she needn't tap and be refused; the phone's next call brings a new pose."""
    submission = draft()
    key = paired(client, submission)
    checks_after(1, 3)
    shoot(key, "front")
    asked = phone(key).json()["check"]
    assert asked["seconds"] == 20
    before = CapturePoseCheck.objects.get(number=1)

    # Still inside the server's 30 seconds: the same check, the same countdown.
    CapturePoseCheck.objects.filter(pk=before.pk).update(
        asked_at=timezone.now() - camera.POSE_GRACE + timedelta(seconds=2)
    )
    assert phone(key).json()["check"]["prompt"] == before.prompt

    CapturePoseCheck.objects.filter(pk=before.pk).update(
        asked_at=timezone.now() - camera.POSE_GRACE - timedelta(seconds=1)
    )
    fresh = phone(key).json()["check"]

    after = CapturePoseCheck.objects.get(number=1)
    assert (after.status, after.missed) == ("asked", 1)
    assert after.pose != before.pose and fresh["prompt"] == after.prompt
    assert fresh["number"] == 1 and fresh["asked_at"] != asked["asked_at"]
    assert pose(key).status_code == 201  # her new countdown has just started


def test_no_check_photo_unless_one_is_asked(client: Client, service: FakeService) -> None:
    key = paired(client, draft())

    response = pose(key)

    assert (response.status_code, response.json()["code"]) == (409, "pose_check_not_asked")


# ---------- ending ----------


def test_ending_stops_the_phone_and_keeps_the_photos(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)
    shoot(key, "front")
    client.force_login(submission.seller)

    body = client.post(f"{SELL}{submission.pk}/camera/end/").json()

    assert (body["state"], body["seconds_left"], body["slots_done"]) == ("ended", 0, 1)
    response = phone(key)
    assert (response.status_code, response.json()["code"]) == (410, "camera_session_over")
    assert SubmissionPhoto.objects.filter(is_current=True).count() == 1


def test_a_session_runs_out_after_thirty_minutes(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)
    CaptureSession.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

    assert monitor(client, submission)["state"] == "expired"
    assert phone(key).status_code == 410
    assert shoot(key, "front").status_code == 410


# ---------- live photos only ----------


# Look-alike fingerprints far apart, so no photo reads as a reused one.
PRINTS = ("0000000000000000", "ffffffffffffffff", "00ff00ff00ff00ff", "ff00ff00ff00ff00")


def passed_live(
    client: Client, key: str, slot: str, phash: str, colour: tuple[int, int, int]
) -> None:
    assert shoot(key, slot, colour).status_code == 201
    photo = SubmissionPhoto.objects.get(capture_shot__code=slot, is_current=True)
    run = MlRun.objects.filter(step="quality", request__images__0__photo_id=str(photo.pk)).get()
    result = quality_result(str(run.pk), photo_ok(photo.pk, phash))
    assert post_result(client, result).status_code == 200


def test_with_live_only_uploads_are_refused(
    client: Client, service: FakeService, settings: Any
) -> None:
    settings.SELL_LIVE_CAMERA_ONLY = True
    submission = draft()
    client.force_login(submission.seller)
    file = SimpleUploadedFile("IMG_0001.jpg", jpeg(), "image/jpeg")

    response = client.post(f"{SELL}{submission.pk}/photos/", {"slot": "front", "photo": file})

    assert (response.status_code, response.json()["code"]) == (409, "live_camera_only")


def test_with_live_only_the_check_needs_a_finished_session(
    client: Client, service: FakeService, settings: Any
) -> None:
    from apps.inventory.submissions.tests.test_results_and_check import passed

    submission = draft()
    passed(client, submission, "front", PRINTS[0], (120, 80, 40))  # uploaded
    key = paired(client, submission)
    checks_after(1, 2)
    settings.SELL_LIVE_CAMERA_ONLY = True
    client.force_login(submission.seller)

    passed_live(client, key, "front", PRINTS[1], (20, 80, 40))
    phone(key)
    assert pose(key).status_code == 201
    passed_live(client, key, "heat_stamp", PRINTS[2], (200, 30, 90))
    client.force_login(submission.seller)
    refused = client.post(f"{SELL}{submission.pk}/check/")
    assert (refused.status_code, refused.json()["code"]) == (422, "live_photos_needed")
    assert [error["code"] for error in refused.json()["errors"]] == ["checks_missing"]

    phone(key)
    assert pose(key).status_code == 201
    client.force_login(submission.seller)
    response = client.post(f"{SELL}{submission.pk}/check/")
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "checking"


def test_with_live_only_an_uploaded_photo_must_be_retaken(
    client: Client, service: FakeService, settings: Any
) -> None:
    from apps.inventory.submissions.tests.test_results_and_check import passed

    submission = draft()
    passed(client, submission, "front", PRINTS[0], (120, 80, 40))
    passed(client, submission, "heat_stamp", PRINTS[1], (60, 80, 40))
    settings.SELL_LIVE_CAMERA_ONLY = True
    client.force_login(submission.seller)

    refused = client.post(f"{SELL}{submission.pk}/check/")

    assert refused.status_code == 422
    errors = refused.json()["errors"]
    assert [(error["field"], error["code"]) for error in errors] == [
        ("front", "not_live"),
        ("heat_stamp", "not_live"),
        ("random_checks", "checks_missing"),
    ]
    assert errors[0]["message"] == "Front: take this photo again with the Samwab camera."


def test_switched_off_uploads_still_work(client: Client, service: FakeService) -> None:
    from apps.inventory.submissions.tests.helpers import upload

    assert upload(client, draft(), "front").status_code == 201


# ---------- staff ----------


def test_staff_see_the_session_and_its_checks(client: Client, service: FakeService) -> None:
    submission = draft()
    key = paired(client, submission)
    checks_after(1, 2)
    shoot(key, "front")
    phone(key)
    pose(key)
    admin_login(client, staff())

    page = client.get(f"/admin/submissions/sellsubmission/{submission.pk}/change/")

    assert page.status_code == 200
    text = page.content.decode()
    session = CaptureSession.objects.get()
    assert "camera sessions (live photos)" in text.lower()
    assert session.code in text and "iPhone, paired" in text
    assert CapturePoseCheck.objects.get(number=1).prompt in text
    assert SubmissionPhoto.objects.get().stamp in text
