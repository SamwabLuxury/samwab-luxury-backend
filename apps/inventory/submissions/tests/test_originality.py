"""Sell flow step 4 (build E41): the originality check in shadow mode and staff decisions.

ML handoff: ``originality_assessments`` (append-only; staff rows override the model's),
``originality_threshold_sets`` (versioned; shadow mode at launch), "What the seller
sees" (a story from reason codes, never a score), STAFF_REVIEW_SLA 60 minutes.
"""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.intelligence.ml.models import (
    MlRun,
    OriginalityAssessment,
    OriginalityThresholdSet,
)
from apps.intelligence.ml.originality import confidence_label, decide, thresholds_in_force
from apps.inventory.submissions import review
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.exceptions import ReviewNotOpenError, ReviewSlotsError
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.inventory.submissions.tests.helpers import (
    SELL,
    FakeService,
    jpeg,
    photo_ok,
    post_result,
    quality_result,
    upload,
)
from apps.inventory.submissions.tests.test_identification import checking, identified
from apps.platform.audit.models import AuditEvent
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import make_staff

pytestmark = pytest.mark.django_db


def confirmed(client: Client) -> tuple[SellSubmission, MlRun]:
    """Checked, identified and confirmed: the originality job has gone out."""
    submission, _, run = checking(client)
    identified(client, run)
    response = client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "classic-flap-medium"},
        content_type="application/json",
    )
    assert response.status_code == 200
    return submission, MlRun.objects.get(step="originality")


def originality(client: Client, run: MlRun, **result: Any) -> Any:
    body = {
        "run_id": str(run.pk),
        "step": "originality",
        "status": "done",
        "model_versions": {"originality": "originality-2027.01.1"},
        "score": 0.94,
        "decision": "accept",
        "evidence": [{"detail": "heat_stamp", "score": 0.91, "status": "consistent"}],
        "weakest_detail": "stitching",
        "missing_slots": [],
        "seller_reasons": ["photos_complete", "matches_reference_model", "details_consistent"],
        "suggested_grade": "excellent",
        **result,
    }
    return post_result(client, body)


def live_thresholds(shadow: bool = False) -> OriginalityThresholdSet:
    """A newer set, in force now, with shadow mode as asked."""
    return OriginalityThresholdSet.objects.create(
        version=OriginalityThresholdSet.objects.count() + 1,
        effective_from=timezone.now() - timedelta(seconds=1),
        accept_at=Decimal("0.9"),
        decline_below=Decimal("0.3"),
        shadow_mode=shadow,
        confidence_bands=[{"from": 0.9, "label": "Strong match"}],
    )


def status(client: Client, submission: SellSubmission) -> dict[str, Any]:
    body: dict[str, Any] = client.get(f"{SELL}{submission.pk}/status/").json()
    return body


def reviewer() -> Any:
    return make_staff("reviewer@samwab.com", roles.REVIEWER)


# ---------- thresholds ----------


def test_launch_thresholds_are_in_shadow_mode() -> None:
    first = thresholds_in_force()
    assert first is not None
    assert (first.version, first.shadow_mode) == (1, True)
    assert (first.accept_at, first.decline_below) == (Decimal("0.9000"), Decimal("0.3000"))


def test_django_decides_from_the_score() -> None:
    sets = thresholds_in_force()
    assert decide(Decimal("0.95"), "accept", sets) == "accept"
    assert decide(Decimal("0.90"), "", sets) == "accept"
    assert decide(Decimal("0.5"), "accept", sets) == "review"  # the service doesn't decide
    assert decide(Decimal("0.29"), "accept", sets) == "decline"
    assert decide(Decimal("0.99"), "unsure", sets) == "unsure"  # not enough evidence
    assert decide(None, "accept", sets) == "review"
    assert decide(Decimal("0.99"), "", None) == "review"


def test_confidence_labels_come_from_the_bands() -> None:
    sets = thresholds_in_force()
    assert confidence_label(Decimal("0.95"), sets) == "Strong match"
    assert confidence_label(Decimal("0.8"), sets) == "Good match"
    assert confidence_label(Decimal("0.5"), sets) == ""
    assert confidence_label(None, sets) == ""


# ---------- the originality job ----------


def test_confirming_the_design_sends_the_originality_check(
    client: Client, service: FakeService
) -> None:
    submission, run = confirmed(client)
    assert run.request["context"]["claimed_model"] == "classic-flap-medium"
    assert len(run.request["images"]) == 2
    assert status(client, submission)["outcome"] is None  # still checking


def test_in_shadow_mode_the_model_advises_and_staff_decide(
    client: Client, service: FakeService
) -> None:
    submission, run = confirmed(client)

    assert originality(client, run).status_code == 200

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.IN_REVIEW
    model = OriginalityAssessment.objects.get()
    assert (model.decided_by, model.decision, model.is_shadow) == ("model", "accept", True)
    assert model.score == Decimal("0.9400")
    assert model.model_version == "originality-2027.01.1"
    assert model.weakest_detail == "stitching"
    assert model.confidence_label == "Strong match"
    response = client.get(f"{SELL}{submission.pk}/status/")
    outcome = response.json()["outcome"]
    assert outcome["decision"] == "in_review"
    assert (
        outcome["message"] == "Our team is taking a closer look. We'll tell you within 60 minutes."
    )
    assert outcome["answer_within_minutes"] == 60
    text = response.content.decode()
    for secret in ("0.94", "stitching", "weakest", "evidence", "score"):
        assert secret not in text


def test_out_of_shadow_mode_an_accept_passes_with_its_story(
    client: Client, service: FakeService
) -> None:
    live_thresholds()
    submission, run = confirmed(client)
    SellSubmission.objects.filter(pk=submission.pk).update(production_year=2019)
    originality(
        client, run, seller_reasons=["photos_complete", "serial_format_consistent", "made_up"]
    )

    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.ACCEPTED
    outcome = status(client, submission)["outcome"]
    assert outcome["decision"] == "accepted"
    assert outcome["message"] == (
        "Your Chanel Classic Flap passed our pre-check. A third-party authenticator confirms "
        "it when a buyer pays."
    )
    assert outcome["reasons"] == [
        {"code": "photos_complete", "sentence": "All required photos were clear."},
        {
            "code": "serial_format_consistent",
            "sentence": "The date code is in the format we expect for the Chanel Classic Flap "
            "and 2019.",
        },
    ]
    assert outcome["confidence_label"] == "Strong match"


@pytest.mark.parametrize(
    ("score", "says", "expected"),
    [
        (0.1, "decline", SubmissionStatus.DECLINED),
        (0.6, "review", SubmissionStatus.IN_REVIEW),
        (0.97, "unsure", SubmissionStatus.MORE_PHOTOS_NEEDED),
    ],
)
def test_out_of_shadow_mode_the_score_moves_the_bag(
    client: Client, service: FakeService, score: float, says: str, expected: str
) -> None:
    live_thresholds()
    submission, run = confirmed(client)
    originality(client, run, score=score, decision=says, missing_slots=["heat_stamp"])
    submission.refresh_from_db()
    assert submission.status == expected


def test_a_declined_bag_reads_politely(client: Client, service: FakeService) -> None:
    live_thresholds()
    submission, run = confirmed(client)
    originality(client, run, score=0.05, seller_reasons=["details_inconsistent"])
    outcome = status(client, submission)["outcome"]
    assert outcome["decision"] == "declined"
    assert outcome["message"].startswith("We can't accept this bag.")
    assert outcome["confidence_label"] is None


def test_a_failed_originality_run_goes_to_staff(client: Client, service: FakeService) -> None:
    submission, run = confirmed(client)
    post_result(
        client,
        {
            "run_id": str(run.pk),
            "step": "originality",
            "status": "failed",
            "error": "step_not_available: originality",
        },
    )
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.IN_REVIEW
    assert not OriginalityAssessment.objects.exists()


def test_only_the_newest_originality_run_counts(client: Client, service: FakeService) -> None:
    submission, first = confirmed(client)
    client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "classic-flap-medium"},
        content_type="application/json",
    )
    assert MlRun.objects.filter(step="originality").count() == 2
    originality(client, first)
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.CHECKING
    assert not OriginalityAssessment.objects.exists()


# ---------- staff decisions ----------


def test_staff_accept_overrides_the_model_and_is_recorded(
    client: Client, service: FakeService
) -> None:
    submission, run = confirmed(client)
    originality(client, run, score=0.6, decision="review")
    model = OriginalityAssessment.objects.get()
    staff = reviewer()

    decided = review.staff_decide(submission, decision="accept", by=staff, note="Stamp matches.")

    assert (decided.decided_by, decided.staff_user, decided.overrides) == ("staff", staff, model)
    assert decided.staff_note == "Stamp matches."
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.ACCEPTED
    outcome = status(client, submission)["outcome"]
    assert outcome["decision"] == "accepted"
    assert [reason["code"] for reason in outcome["reasons"]] == [
        "photos_complete",
        "matches_reference_model",
        "details_consistent",
    ]
    event = AuditEvent.objects.get(object_id=str(submission.pk), action__endswith="staff_decided")
    assert event.changes == {"decision": "accept", "slots": [], "model_said": "review"}
    assert "Stamp matches." not in client.get(f"{SELL}{submission.pk}/status/").content.decode()


def test_staff_can_decide_before_the_model_answers(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    review.staff_decide(submission, decision="decline", by=reviewer())
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.DECLINED
    assert OriginalityAssessment.objects.get().overrides is None


def test_a_decided_bag_cant_be_decided_again(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    staff = reviewer()
    review.staff_decide(submission, decision="accept", by=staff)
    with pytest.raises(ReviewNotOpenError):
        review.staff_decide(submission, decision="decline", by=staff)


@pytest.mark.parametrize("slots", [[], ["heat_stamp", "nope"]])
def test_more_photos_needs_known_slots(
    client: Client, service: FakeService, slots: list[str]
) -> None:
    submission, _ = confirmed(client)
    with pytest.raises(ReviewSlotsError):
        review.staff_decide(submission, decision="unsure", by=reviewer(), slots_wanted=slots)


def test_more_photos_round_trip(
    client: Client, service: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission, _ = confirmed(client)
    review.staff_decide(submission, decision="unsure", by=reviewer(), slots_wanted=["heat_stamp"])

    body = status(client, submission)
    assert body["status"] == "more_photos_needed"
    assert body["outcome"]["decision"] == "more_photos_needed"
    assert body["outcome"]["requested_slots"] == ["heat_stamp"]
    assert body["outcome"]["message"] == (
        "We couldn't see enough detail to finish the check. Please retake the heat stamp "
        "close-up in daylight."
    )
    [stamp] = [slot for slot in body["slots"] if slot["code"] == "heat_stamp"]
    assert stamp["state"] == "retake"
    assert stamp["photo"]["reason"] == "needs_more_evidence"
    assert body["missing_slots"] == ["heat_stamp"]
    assert body["ready_to_check"] is False

    # Asking again before the new photo is refused, naming it.
    refused = client.post(f"{SELL}{submission.pk}/check/")
    assert refused.status_code == 422
    assert refused.json()["errors"] == [
        {
            "field": "heat_stamp",
            "code": "needs_more_evidence",
            "message": "We couldn't see enough detail in your heat stamp close-up photo. "
            "Please take it again in daylight.",
        }
    ]

    # A new photo that passes, then the check goes straight to originality.
    assert upload(client, submission, "heat_stamp", jpeg(colour=(9, 8, 7))).status_code == 201
    new = SubmissionPhoto.objects.get(
        submission=submission, capture_shot__code="heat_stamp", is_current=True
    )
    quality = MlRun.objects.get(request__images__0__photo_id=str(new.pk))
    post_result(client, quality_result(str(quality.pk), photo_ok(new.pk, "3333333333333333")))
    assert status(client, submission)["ready_to_check"] is True
    service.sent.clear()
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(f"{SELL}{submission.pk}/check/").status_code == 200
    assert [job["step"] for job in service.sent] == ["originality"]
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.CHECKING


# ---------- the admin ----------


def test_the_review_queue_and_review_page(client: Client, service: FakeService) -> None:
    from apps.inventory.catalog.models import ProductModel
    from apps.inventory.passports.tests.helpers import verified
    from apps.inventory.pieces.models import Media
    from apps.inventory.pieces.tests.helpers import make_piece
    from apps.users.accounts.tests.helpers import admin_login

    submission, run = confirmed(client)
    originality(client, run, score=0.6, decision="review")
    house = make_piece(product_model=ProductModel.objects.get(slug="classic-flap-medium"))
    verified(house)
    Media.objects.create(
        piece=house, kind="listing", file="pieces/ref.jpg", sha256="b" * 64, width=9, height=9
    )
    staff = reviewer()
    admin_login(client, staff)

    queue = client.get("/admin/submissions/bagtoreview/")
    assert queue.status_code == 200
    assert "Staff review · 0.6000" in queue.content.decode()

    url = f"/admin/submissions/bagtoreview/{submission.pk}/review/"
    page = client.get(url)
    text = page.content.decode()
    assert page.status_code == 200
    assert "0.6000" in text and "stitching" in text and "pieces/ref.jpg" in text

    missing = client.post(url, {"decision": "unsure", "note": "x"})
    assert "Choose the photos the seller should take again." in missing.content.decode()

    done = client.post(url, {"decision": "unsure", "slots": ["front"], "note": "Blurry logo"})
    assert done.status_code == 302
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.MORE_PHOTOS_NEEDED
    assert str(submission.pk) not in client.get("/admin/submissions/bagtoreview/").content.decode()


def test_only_reviewers_see_the_queue(client: Client, service: FakeService) -> None:
    from apps.users.accounts.tests.helpers import admin_login

    submission, _ = confirmed(client)
    admin_login(client, make_staff("intake@samwab.com", roles.INTAKE_STAFF))
    assert client.get("/admin/submissions/bagtoreview/").status_code == 403
    assert client.get(f"/admin/submissions/bagtoreview/{submission.pk}/review/").status_code == 403


def test_threshold_sets_are_new_versions_never_edits(client: Client) -> None:
    from apps.users.accounts.models import User
    from apps.users.accounts.tests.helpers import admin_login

    boss = User.objects.create_superuser("boss@samwab.com", "correct-horse-9")
    admin_login(client, boss)
    first = thresholds_in_force()
    assert first is not None
    assert client.get(f"/admin/ml/originalitythresholdset/{first.pk}/change/").status_code == 200
    edit = client.post(
        f"/admin/ml/originalitythresholdset/{first.pk}/change/",
        {"accept_at": "0.5", "decline_below": "0.1"},
    )
    assert edit.status_code == 403
    soon = (timezone.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    added = client.post(
        "/admin/ml/originalitythresholdset/add/",
        {
            "effective_from_0": soon[:10],
            "effective_from_1": soon[11:],
            "accept_at": "0.92",
            "decline_below": "0.25",
            "shadow_mode": "on",
            "confidence_bands": "[]",
            "note": "Tighter",
        },
    )
    assert added.status_code == 302, added.content.decode()[:500]
    newest = OriginalityThresholdSet.objects.get(version=2)
    assert newest.created_by == boss
    assert thresholds_in_force() == first  # not in force until tomorrow
