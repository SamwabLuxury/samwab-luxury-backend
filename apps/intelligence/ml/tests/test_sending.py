"""Sending jobs to the photo service and resending stuck ones (build E38; ML contract
Part A1: signed jobs, 202 ``accepted`` or ``already_running``, 401, 422)."""

import http.server
import threading
from datetime import timedelta
from typing import Any, ClassVar

import pytest
from django.test import Client
from django.utils import timezone

from apps.intelligence.ml import jobs, services
from apps.intelligence.ml.client import Answer, sign, signature_is_valid
from apps.intelligence.ml.models import MlRun
from apps.inventory.submissions.models import SubmissionPhoto
from apps.inventory.submissions.tests.helpers import FakeService, draft, upload

pytestmark = pytest.mark.django_db


def queued_run(client: Client) -> MlRun:
    assert upload(client, draft(), "front").status_code == 201
    return MlRun.objects.get()


def test_a_202_moves_the_run_to_running(client: Client, service: FakeService) -> None:
    run = queued_run(client)
    assert services.send(run.pk) == "sent"
    run.refresh_from_db()
    assert (run.status, run.attempts) == ("running", 1)


def test_already_running_is_also_fine(client: Client, service: FakeService) -> None:
    run = queued_run(client)
    service.answer = Answer(202, {"run_id": str(run.pk), "status": "already_running"})
    assert services.send(run.pk) == "sent"


def test_an_unreachable_service_leaves_the_run_queued(client: Client, service: FakeService) -> None:
    run = queued_run(client)
    service.unreachable = True
    assert services.send(run.pk) == "unreachable"
    run.refresh_from_db()
    assert (run.status, run.attempts) == ("queued", 1)


def test_a_401_is_retried_later_and_a_422_fails_the_run(
    client: Client, service: FakeService
) -> None:
    run = queued_run(client)
    service.answer = Answer(401, {"detail": "bad signature"})
    assert services.send(run.pk) == "unreachable"
    service.answer = Answer(422, {"detail": "callback_url host not allowed"})
    assert services.send(run.pk) == "refused"
    run.refresh_from_db()
    assert run.status == "failed"
    assert "callback_url host not allowed" in run.error
    photo = SubmissionPhoto.objects.get()
    assert (photo.quality_status, photo.quality_reason) == ("retake", "check_failed")


def test_a_finished_run_is_never_sent_again(client: Client, service: FakeService) -> None:
    run = queued_run(client)
    MlRun.objects.filter(pk=run.pk).update(status="done")
    assert services.send(run.pk) == "skipped"
    assert service.sent == []


def test_the_job_resends_stuck_runs_and_fails_them_after_five_tries(
    client: Client, service: FakeService
) -> None:
    run = queued_run(client)
    long_ago = timezone.now() - timedelta(minutes=30)

    # Never sent (no commit in this test): sent now.
    assert jobs.resend_stuck_runs(float("inf")) == {
        "sent": 1,
        "unreachable": 0,
        "failed": 0,
        "left": 0,
    }
    # Sent and accepted, but no answer for 30 minutes: sent again.
    MlRun.objects.filter(pk=run.pk).update(last_sent_at=long_ago)
    assert jobs.resend_stuck_runs(float("inf"))["sent"] == 1
    # Sent lately: left alone.
    assert jobs.resend_stuck_runs(float("inf"))["sent"] == 0
    # Five tries used up: failed, and the photo asks for a new upload.
    MlRun.objects.filter(pk=run.pk).update(attempts=5, last_sent_at=long_ago)
    assert jobs.resend_stuck_runs(float("inf"))["failed"] == 1
    run.refresh_from_db()
    assert (run.status, run.error) == ("failed", "no_answer")


def test_the_job_does_nothing_without_the_service_set(client: Client, settings: Any) -> None:
    queued_run(client)
    assert jobs.resend_stuck_runs(float("inf")) == {"not_configured": 1}


def test_the_job_is_registered() -> None:
    from apps.platform.core.jobs import registered

    assert "resend_stuck_ml_runs" in [job.name for job in registered()]


def test_signatures(settings: Any) -> None:
    settings.ML_WEBHOOK_SECRET = "s"  # noqa: S105 (a test value)
    body = b'{"a":1}'
    assert signature_is_valid(body, sign(body))
    assert not signature_is_valid(body + b" ", sign(body))
    assert not signature_is_valid(body, None)
    settings.ML_WEBHOOK_SECRET = ""
    assert not signature_is_valid(body, sign(body, ""))


def test_a_job_has_at_most_40_photos() -> None:
    submission = draft()
    with pytest.raises(ValueError, match="40"):
        services.start_run(submission, "quality", images=[{}] * 41, context={})


# ---------- the real sender, against a small local server ----------


class _Recorder(http.server.BaseHTTPRequestHandler):
    answers: ClassVar[list[tuple[int, bytes]]] = []
    seen: ClassVar[list[dict[str, Any]]] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).seen.append({"path": self.path, "headers": dict(self.headers), "body": body})
        status, answer = type(self).answers.pop(0)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args: Any) -> None:  # keep test output quiet
        return


@pytest.fixture
def local_service(settings: Any) -> Any:
    server = http.server.HTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings.ML_SERVICE_URL = f"http://127.0.0.1:{server.server_port}/"
    settings.ML_WEBHOOK_SECRET = "local-secret"  # noqa: S105 (a test value)
    settings.ML_CALLBACK_URL = "https://api.example.test/webhooks/ml/"
    _Recorder.answers, _Recorder.seen = [], []
    yield _Recorder
    server.shutdown()


def test_the_real_sender_posts_signed_json_and_reads_the_answer(local_service: Any) -> None:
    from apps.intelligence.ml.client import send_job

    local_service.answers = [(202, b'{"run_id": "r1", "status": "accepted"}'), (422, b"oops")]
    answer = send_job({"run_id": "r1", "step": "quality"})
    assert answer == Answer(202, {"run_id": "r1", "status": "accepted"})
    [seen] = local_service.seen
    assert seen["path"] == "/v1/jobs"
    assert seen["body"] == b'{"run_id":"r1","step":"quality"}'
    assert seen["headers"]["X-Samwab-Signature"] == sign(seen["body"], "local-secret")
    assert seen["headers"]["Content-Type"] == "application/json"
    # An error status is an answer too, even with a body that isn't JSON.
    assert send_job({"run_id": "r1"}) == Answer(422, {})


def test_the_real_sender_raises_when_nothing_listens(settings: Any) -> None:
    from apps.intelligence.ml.client import send_job

    settings.ML_SERVICE_URL = "http://127.0.0.1:9"  # the discard port: nothing answers
    settings.ML_WEBHOOK_SECRET = "s"  # noqa: S105 (a test value)
    with pytest.raises(OSError):
        send_job({"run_id": "r1"})


def test_the_job_counts_refused_and_unreachable_runs_and_stops_in_time(
    client: Client, service: FakeService
) -> None:
    queued_run(client)
    service.unreachable = True
    assert jobs.resend_stuck_runs(float("inf"))["unreachable"] == 1
    MlRun.objects.update(last_sent_at=None)
    service.unreachable = False
    service.answer = Answer(422, {"detail": "bad body"})
    assert jobs.resend_stuck_runs(float("inf"))["failed"] == 1
    upload(client, draft(), "heat_stamp")
    assert jobs.resend_stuck_runs(0.0)["left"] == 1
