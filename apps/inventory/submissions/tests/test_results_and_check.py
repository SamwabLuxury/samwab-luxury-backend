"""Sell flow step 2 (build E38): the photo service's results, the reuse check, the check
itself and the seller's status screen.

ML handoff: ``ml_runs``, ``ml_model_versions``, ``POST /webhooks/ml/``, ``POST …/check/``,
``GET …/status/``; the 9 Dec additions (Part A): raw-body signature, 2xx for a run
already taken in, ``unreadable``, reuse across submissions by sha256 or phash.
"""

from typing import Any

import pytest
from django.test import Client

from apps.intelligence.ml.enums import RunStatus
from apps.intelligence.ml.models import MlModelVersion, MlRun
from apps.inventory.submissions.enums import QualityStatus, SubmissionStatus
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.inventory.submissions.tests.helpers import (
    SELL,
    FakeService,
    chanel_flap,
    draft,
    jpeg,
    photo_ok,
    photo_retake,
    post_result,
    quality_result,
    seller,
    upload,
)

pytestmark = pytest.mark.django_db


def photo_in(
    client: Client, submission: SellSubmission, slot: str, **kwargs: Any
) -> SubmissionPhoto:
    assert upload(client, submission, slot, **kwargs).status_code == 201
    return SubmissionPhoto.objects.get(
        submission=submission, capture_shot__code=slot, is_current=True
    )


def run_for(photo: SubmissionPhoto) -> MlRun:
    return MlRun.objects.filter(step="quality", request__images__0__photo_id=str(photo.pk)).get()


def passed(
    client: Client, submission: SellSubmission, slot: str, phash: str, colour: tuple[int, int, int]
) -> SubmissionPhoto:
    photo = photo_in(client, submission, slot, data=jpeg(colour=colour))
    assert (
        post_result(
            client, quality_result(str(run_for(photo).pk), photo_ok(photo.pk, phash))
        ).status_code
        == 200
    )
    photo.refresh_from_db()
    return photo


# ---------- the webhook ----------


def test_a_good_photo_is_marked_ok(client: Client, service: FakeService) -> None:
    submission = draft()
    photo = photo_in(client, submission, "front")
    run = run_for(photo)

    response = post_result(
        client,
        quality_result(str(run.pk), photo_ok(photo.pk, warehouse_uri="gs://samwab-ml/raw/1.jpg")),
    )

    assert response.status_code == 200
    assert response.json() == {"received": True, "run_id": str(run.pk), "status": "done"}
    photo.refresh_from_db()
    assert photo.quality_status == QualityStatus.OK
    assert photo.phash == "8f0f3c3c0e0e1f1f"
    assert photo.warehouse_uri == "gs://samwab-ml/raw/1.jpg"
    run.refresh_from_db()
    assert run.status == RunStatus.DONE
    assert run.model_versions == {"quality_gate": "qg-1.0.0", "slot_checker": "clip-zs-1.0.0"}
    assert set(MlModelVersion.objects.values_list("component", "version")) == {
        ("quality_gate", "qg-1.0.0"),
        ("slot_checker", "clip-zs-1.0.0"),
    }


def test_a_bad_photo_asks_for_a_retake_naming_the_slot_and_the_fix(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    photo = photo_in(client, submission, "heat_stamp")
    post_result(
        client, quality_result(str(run_for(photo).pk), photo_retake(photo.pk, "too_blurry"))
    )

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.RETAKE_NEEDED
    client.force_login(submission.seller)
    [slot] = [
        s for s in client.get(f"{SELL}{submission.pk}/shots/").json() if s["code"] == "heat_stamp"
    ]
    assert slot["state"] == "retake"
    assert slot["photo"]["reason"] == "too_blurry"
    assert slot["photo"]["message"] == (
        "Your heat stamp close-up photo is blurry. Hold the phone still and tap to focus."
    )

    # A new photo in that slot clears it.
    photo_in(client, submission, "heat_stamp", data=jpeg(colour=(1, 2, 3)))
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.DRAFT


def test_unreadable_and_unknown_reasons(client: Client, service: FakeService) -> None:
    submission = draft()
    first = photo_in(client, submission, "front")
    post_result(
        client, quality_result(str(run_for(first).pk), photo_retake(first.pk, "unreadable"))
    )
    second = photo_in(client, submission, "heat_stamp")
    post_result(
        client, quality_result(str(run_for(second).pk), photo_retake(second.pk, "new_code"))
    )
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.quality_reason == "unreadable"
    assert second.quality_reason == "check_failed"


def test_a_failed_run_asks_her_to_upload_again(client: Client, service: FakeService) -> None:
    submission = draft()
    photo = photo_in(client, submission, "front")
    response = post_result(
        client,
        {
            "run_id": str(run_for(photo).pk),
            "step": "quality",
            "status": "failed",
            "error": "internal_error: KeyError",
        },
    )
    assert response.status_code == 200
    photo.refresh_from_db()
    assert (photo.quality_status, photo.quality_reason) == ("retake", "check_failed")
    assert run_for(photo).error == "internal_error: KeyError"


def test_a_result_taken_in_twice_changes_nothing_and_still_answers_200(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    photo = photo_in(client, submission, "front")
    run = run_for(photo)
    post_result(client, quality_result(str(run.pk), photo_ok(photo.pk)))
    again = post_result(client, quality_result(str(run.pk), photo_retake(photo.pk, "glare")))
    assert again.status_code == 200
    photo.refresh_from_db()
    assert photo.quality_status == "ok"


def test_a_wrong_or_missing_signature_is_401(client: Client, service: FakeService) -> None:
    submission = draft()
    photo = photo_in(client, submission, "front")
    result = quality_result(str(run_for(photo).pk), photo_ok(photo.pk))
    wrong = post_result(client, result, secret="wrong")  # noqa: S106 (a test value)
    assert wrong.status_code == 401
    assert (
        client.post("/webhooks/ml/", data=result, content_type="application/json").status_code
        == 401
    )
    photo.refresh_from_db()
    assert photo.quality_status == "pending"


def test_the_signature_covers_the_raw_bytes(client: Client, service: FakeService) -> None:
    from apps.intelligence.ml.client import sign

    submission = draft()
    photo = photo_in(client, submission, "front")
    # Spaces and key order the service would never send: only the exact bytes are signed.
    body = (
        f'{{"photos": [{{"photo_id": "{photo.pk}", "quality_status": "ok", "metrics": {{}}}}], '
        f'"run_id": "{run_for(photo).pk}", "status": "done", "step": "quality"}}'
    ).encode()
    response = client.post(
        "/webhooks/ml/",
        data=body,
        content_type="application/json",
        headers={"X-Samwab-Signature": sign(body, "test-ml-secret")},
    )
    assert response.status_code == 200


def test_an_unknown_run_or_a_garbled_result(client: Client, service: FakeService) -> None:
    unknown = quality_result("0193b6b0-0000-7000-8000-000000000000")
    assert post_result(client, unknown).status_code == 404
    assert post_result(client, {"status": "done"}).json()["code"] == "ml_result_not_understood"
    assert post_result(client, {"run_id": "x", "status": "maybe"}).status_code == 400


# ---------- reused photos (Django's own check, Part A5) ----------


def test_the_same_file_in_another_sellers_submission_is_reused(
    client: Client, service: FakeService
) -> None:
    same = jpeg(colour=(9, 9, 9))
    first = photo_in(client, draft(), "front", data=same)
    other = draft(seller("copycat@example.com"))
    copy = photo_in(client, other, "front", data=same)
    assert copy.sha256 == first.sha256
    post_result(
        client, quality_result(str(run_for(copy).pk), photo_ok(copy.pk, "0000000000000000"))
    )
    copy.refresh_from_db()
    assert (copy.quality_status, copy.quality_reason) == ("retake", "reused_photo")


def test_a_look_alike_within_6_bits_is_reused_and_7_bits_is_not(
    client: Client, service: FakeService
) -> None:
    passed(client, draft(), "front", "ffff000000000000", (10, 10, 10))
    other = draft(seller("b@example.com"))
    near = photo_in(client, other, "front", data=jpeg(colour=(20, 20, 20)))
    post_result(
        client, quality_result(str(run_for(near).pk), photo_ok(near.pk, "ffff00000000003f"))
    )
    near.refresh_from_db()
    assert near.quality_reason == "reused_photo"  # 6 bits apart

    far_owner = draft(seller("c@example.com"))
    far = photo_in(client, far_owner, "front", data=jpeg(colour=(30, 30, 30)))
    post_result(client, quality_result(str(run_for(far).pk), photo_ok(far.pk, "ffff0000000fe000")))
    far.refresh_from_db()
    assert far.quality_status == "ok"  # 7 bits from the first, 13 from the second


def test_her_own_re_upload_in_the_same_slot_is_not_reuse(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    same = jpeg(colour=(50, 50, 50))
    passed(client, submission, "front", "1234123412341234", (50, 50, 50))
    again = photo_in(client, submission, "front", data=same)
    post_result(
        client, quality_result(str(run_for(again).pk), photo_ok(again.pk, "1234123412341234"))
    )
    again.refresh_from_db()
    assert again.quality_status == "ok"


def test_the_same_picture_in_two_of_her_slots_is_reuse(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    passed(client, submission, "front", "abcdabcdabcdabcd", (60, 60, 60))
    box = photo_in(client, submission, "box", data=jpeg(colour=(61, 60, 60)))
    post_result(client, quality_result(str(run_for(box).pk), photo_ok(box.pk, "abcdabcdabcdabcd")))
    box.refresh_from_db()
    assert box.quality_reason == "reused_photo"


# ---------- asking for the check ----------


def ask(client: Client, submission: SellSubmission) -> Any:
    client.force_login(submission.seller)
    return client.post(f"{SELL}{submission.pk}/check/")


def test_the_check_waits_for_every_required_slot_naming_them(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    response = ask(client, submission)
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "required_shots_missing"
    assert body["detail"] == (
        "We need 2 more photos before we can check your bag: front and heat stamp close-up."
    )
    assert [error["field"] for error in body["errors"]] == ["front", "heat_stamp"]


def test_a_photo_to_retake_blocks_the_check_with_its_fix(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    passed(client, submission, "front", "1111111111111111", (1, 1, 1))
    bad = photo_in(client, submission, "heat_stamp", data=jpeg(colour=(2, 2, 2)))
    post_result(client, quality_result(str(run_for(bad).pk), photo_retake(bad.pk, "glare")))
    body = ask(client, submission).json()
    assert body["detail"] == "Retake your heat stamp close-up photo before we can check your bag."
    assert body["errors"] == [
        {
            "field": "heat_stamp",
            "code": "glare",
            "message": "Your heat stamp close-up photo has glare. Tilt the bag or move away "
            "from direct light.",
        }
    ]


def test_a_photo_still_being_checked_holds_the_check(client: Client, service: FakeService) -> None:
    submission = draft()
    passed(client, submission, "front", "1111111111111111", (1, 1, 1))
    photo_in(client, submission, "heat_stamp", data=jpeg(colour=(2, 2, 2)))
    response = ask(client, submission)
    assert response.status_code == 409
    assert response.json()["code"] == "photos_still_checking"


def test_with_every_required_slot_ok_the_check_starts_and_the_bag_is_identified(
    client: Client, service: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission = draft()
    front = passed(client, submission, "front", "1111111111111111", (1, 1, 1))
    stamp = passed(client, submission, "heat_stamp", "2222222222222222", (2, 2, 2))
    service.sent.clear()

    with django_capture_on_commit_callbacks(execute=True):
        response = ask(client, submission)

    assert response.status_code == 200
    assert response.json()["status"] == "checking"
    assert response.json()["can_change"] is False
    submission.refresh_from_db()
    assert submission.submitted_at is not None
    [job] = service.sent
    assert job["step"] == "identify"
    assert {image["photo_id"] for image in job["images"]} == {str(front.pk), str(stamp.pk)}

    # Asking again changes nothing and sends nothing.
    with django_capture_on_commit_callbacks(execute=True):
        assert ask(client, submission).status_code == 200
    assert len(service.sent) == 1


# ---------- the seller's status screen ----------


def test_the_status_shows_slots_and_the_identification_never_a_score(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    passed(client, submission, "front", "1111111111111111", (1, 1, 1))
    passed(client, submission, "heat_stamp", "2222222222222222", (2, 2, 2))
    client.force_login(submission.seller)
    before = client.get(f"{SELL}{submission.pk}/status/").json()
    assert before["ready_to_check"] is True
    assert before["missing_slots"] == []
    assert before["identification"] is None

    ask(client, submission)
    run = MlRun.objects.get(step="identify")
    chanel_flap()
    post_result(
        client,
        {
            "run_id": str(run.pk),
            "step": "identify",
            "status": "done",
            "model_versions": {"embedder": "dinov2:dinov2-small", "reference_index": "ref-1"},
            "candidates": [
                {"brand": "chanel", "product_model": "classic-flap-medium", "similarity": 0.91},
                {"brand": "nobody", "product_model": "unknown", "similarity": 0.5},
            ],
            "claimed_rank": 1,
            "embeddings": [{"photo_id": "x", "model": "fake", "vector": [0.1] * 8}],
        },
    )

    response = client.get(f"{SELL}{submission.pk}/status/")
    body = response.json()
    assert body["status"] == "checking"
    assert body["ready_to_check"] is False
    assert body["identification"] == {
        "candidates": [
            {
                "brand": {"slug": "chanel", "name": "Chanel"},
                "product_model": {"slug": "classic-flap-medium", "name": "Classic Flap"},
            }
        ],
        "claimed_rank": 1,
        "suggested_brand": {"slug": "chanel", "name": "Chanel"},  # build E71
        "confirmed": None,
        "needs_confirmation": True,  # build E40
        "typed_model": None,  # build E62
    }
    assert body["outcome"] is None and body["price"] is None
    text = response.content.decode()
    for secret in ("similarity", "0.91", "score", "metrics", "phash"):
        assert secret not in text


def test_missing_slots_counts_only_required_ones(client: Client, service: FakeService) -> None:
    submission = draft()
    client.force_login(submission.seller)
    body = client.get(f"{SELL}{submission.pk}/status/").json()
    assert body["missing_slots"] == ["front", "heat_stamp"]
    assert [slot["code"] for slot in body["slots"]] == ["front", "heat_stamp", "box"]
