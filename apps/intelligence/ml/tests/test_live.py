"""The photo service, live (build E51; the ML team's "backend guide", 14 Dec 2026).

- Jobs wait up to 90 s in the 5-minute job (a cold start takes about a minute), but
  only a few seconds inside a seller's own request, so her upload never hangs.
- A run with no result 5 minutes after the service took it is sent again, same run_id.
- ``training_consent`` is true on every job (the lead, 14 Dec: the terms cover it).
- The job's context carries what we know about the bag and the seller.
- The service is woken (``GET /health``) when a seller starts a bag.
- What turned out to be true goes back to ``POST /v1/outcomes``: her confirmed
  design, and staff decisions at review.
"""

from datetime import timedelta
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.intelligence.ml import client as ml_client
from apps.intelligence.ml import jobs, services
from apps.intelligence.ml.client import Answer
from apps.intelligence.ml.models import MlOutcome, MlRun
from apps.inventory.submissions import review
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import (
    SELL,
    FakeService,
    draft,
    seller,
    upload,
)
from apps.inventory.submissions.tests.test_identification import checking, identified
from apps.inventory.submissions.tests.test_originality import confirmed, originality
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import make_staff

pytestmark = pytest.mark.django_db


@pytest.fixture
def commits(django_capture_on_commit_callbacks: Any) -> Any:
    """Runs what waits for the commit (sending a job, waking the service), as in production."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


# ---------- waiting for a cold start ----------


def test_a_seller_request_waits_briefly_and_the_job_waits_90_seconds(
    client: Client, service: FakeService, commits: Any
) -> None:
    with commits():
        assert upload(client, draft(), "front").status_code == 201
    assert service.timeouts == [services.IN_REQUEST_TIMEOUT]
    assert services.IN_REQUEST_TIMEOUT <= 15

    MlRun.objects.update(status="queued", last_sent_at=None)
    jobs.resend_stuck_runs(float("inf"))
    assert service.timeouts[-1] == services.JOB_TIMEOUT == 90


def test_a_run_with_no_result_is_resent_after_five_minutes_with_the_same_run_id(
    client: Client, service: FakeService, commits: Any
) -> None:
    with commits():
        upload(client, draft(), "front")
    run = MlRun.objects.get()
    assert run.status == "running"

    MlRun.objects.update(last_sent_at=timezone.now() - timedelta(minutes=4))
    assert services.stuck_runs() == []
    MlRun.objects.update(last_sent_at=timezone.now() - timedelta(minutes=5, seconds=1))
    jobs.resend_stuck_runs(float("inf"))
    assert [job["run_id"] for job in service.sent] == [str(run.pk), str(run.pk)]


# ---------- what a job carries ----------


def test_every_job_says_training_consent_even_without_her_own_tick(
    client: Client, service: FakeService, commits: Any
) -> None:
    submission = draft()
    assert submission.training_consent is False
    with commits():
        upload(client, submission, "front")
    assert service.sent[0]["context"]["training_consent"] is True


def test_the_job_context_carries_what_we_know_about_the_bag_and_the_seller(
    client: Client, service: FakeService, commits: Any
) -> None:
    her = seller()
    SellSubmission.objects.filter(pk=draft(her).pk).update(status=SubmissionStatus.DECLINED)
    submission = draft(her)
    SellSubmission.objects.filter(pk=submission.pk).update(
        size_label="Medium",
        material="Lambskin",
        production_year=2019,
        declared_condition="excellent",
        completeness=["dust_bag", "box"],
    )
    submission.refresh_from_db()
    with commits():
        upload(client, submission, "front")

    context = service.sent[-1]["context"]
    assert context["condition_grade"] == "excellent"
    assert context["size_label"] == "Medium"
    assert context["material"] == "Lambskin"
    assert context["production_year"] == 2019
    assert context["accessories"] == ["dust_bag", "box"]
    assert context["seller_account_age_days"] == 0
    assert context["seller_past_rejections"] == 1
    assert context["claimed_brand"] == "chanel"
    # Nothing that would identify her.
    assert "email" not in str(context)
    assert her.email not in str(context)


# ---------- waking the service ----------


def test_starting_a_bag_wakes_the_service(
    client: Client, service: FakeService, commits: Any
) -> None:
    draft()  # the bags checklist is in place
    SellSubmission.objects.all().delete()
    client.force_login(seller())
    with commits():
        response = client.post(
            SELL,
            data={"category": "bags"},
            content_type="application/json",
            headers={"Idempotency-Key": "k-wake-1"},
        )
    assert response.status_code == 201
    assert service.pings == ["https://ml.example.test/health"]


def test_waking_is_at_most_once_a_minute(service: FakeService) -> None:
    ml_client.wake()
    ml_client.wake()
    assert len(service.pings) == 1


def test_nothing_is_woken_without_the_service_set(settings: Any, monkeypatch: Any) -> None:
    settings.ML_SERVICE_URL = ""
    pinged: list[str] = []
    monkeypatch.setattr(ml_client, "pinger", pinged.append)
    ml_client.wake()
    assert pinged == []


# ---------- outcomes: what turned out to be true ----------


def test_her_confirmed_design_is_sent_back_as_an_outcome(
    client: Client, service: FakeService
) -> None:
    submission, _ = confirmed(client)
    identify = MlRun.objects.get(step="identify")

    [outcome] = MlOutcome.objects.all()
    assert outcome.run == identify
    assert (outcome.step, outcome.source) == ("identify", "seller_confirmed")
    assert (outcome.brand, outcome.model) == ("chanel", "classic-flap-medium")

    service.sent.clear()
    counts = jobs.send_outcomes(float("inf"))
    assert counts == {"sent": 1, "failed": 0, "left": 0}
    [sent] = service.sent
    assert sent["url"] == "https://ml.example.test/v1/outcomes"
    assert sent["outcomes"] == [
        {
            "run_id": str(identify.pk),
            "step": "identify",
            "source": "seller_confirmed",
            "submission_id": str(submission.pk),
            "brand": "chanel",
            "model": "classic-flap-medium",
        }
    ]
    outcome.refresh_from_db()
    assert outcome.sent_at is not None
    assert jobs.send_outcomes(float("inf")) == {"sent": 0, "failed": 0, "left": 0}


def test_a_staff_decision_at_review_is_sent_back_too(client: Client, service: FakeService) -> None:
    submission, run = confirmed(client)
    originality(client, run)
    staff = make_staff("reviewer@example.com", roles.REVIEWER)
    review.staff_decide(submission, decision="decline", by=staff, note="Stitch count off")

    outcome = MlOutcome.objects.get(source="staff")
    assert outcome.run == run
    assert outcome.step == "originality"
    assert outcome.authenticity == "not_authentic"
    # Staff notes may name people: never sent.
    assert outcome.note == ""


def test_asking_for_more_photos_tells_the_service_nothing(
    client: Client, service: FakeService
) -> None:
    submission, run = confirmed(client)
    originality(client, run)
    staff = make_staff("reviewer@example.com", roles.REVIEWER)
    review.staff_decide(submission, decision="unsure", by=staff, slots_wanted=["front"])
    assert not MlOutcome.objects.filter(source="staff").exists()


def test_outcomes_wait_while_the_service_is_away_and_stop_when_it_refuses(
    client: Client, service: FakeService
) -> None:
    confirmed(client)
    service.unreachable = True
    assert jobs.send_outcomes(float("inf")) == {"sent": 0, "failed": 0, "left": 1}
    service.unreachable = False
    service.answer = Answer(422, {"detail": "bad outcome"})
    assert jobs.send_outcomes(float("inf")) == {"sent": 0, "failed": 1, "left": 0}
    outcome = MlOutcome.objects.get()
    assert outcome.sent_at is None
    assert "bad outcome" in outcome.error
    assert jobs.send_outcomes(float("inf")) == {"sent": 0, "failed": 0, "left": 0}


def test_no_outcome_without_an_identify_run(client: Client, service: FakeService) -> None:
    submission, _, run = checking(client)
    identified(client, run)
    MlRun.objects.filter(step="identify").delete()
    client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "classic-flap-medium"},
        content_type="application/json",
    )
    assert not MlOutcome.objects.exists()


def test_the_outcomes_job_is_registered() -> None:
    from apps.platform.core.jobs import registered

    assert "send_ml_outcomes" in [job.name for job in registered()]


# ---------- the words: never "authentic" ----------


def test_a_passed_check_never_calls_the_bag_authentic(client: Client, service: FakeService) -> None:
    submission, run = confirmed(client)
    originality(client, run)
    staff = make_staff("reviewer@example.com", roles.REVIEWER)
    review.staff_decide(submission, decision="accept", by=staff)

    found = review.outcome(SellSubmission.objects.get(pk=submission.pk))
    assert found is not None
    sentences = " ".join(reason["sentence"] for reason in found["reasons"])
    assert "The details we check match what we expect for this model." in sentences
    assert "authentic" not in sentences.lower()
