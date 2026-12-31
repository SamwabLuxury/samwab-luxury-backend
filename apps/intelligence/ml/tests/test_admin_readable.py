"""Build E78: the photo service's records in the admin read in words, and point to the
review page (the ML engineer's voice note, 27 Dec 2026: "why is it returning a JSON
load to the admin?")."""

import pytest
from django.test import Client

from apps.intelligence.ml.models import MlRun, OriginalityAssessment
from apps.inventory.submissions.tests.helpers import FakeService
from apps.inventory.submissions.tests.test_originality import confirmed, originality
from apps.inventory.submissions.tests.test_staff_advice import ADVICE, staff
from apps.users.accounts.tests.helpers import admin_login

pytestmark = pytest.mark.django_db


def superuser() -> object:
    """The ML pages are for superusers (the ML engineer, the lead)."""
    member = staff()
    member.is_superuser = True
    member.save(update_fields=["is_superuser"])
    return member


def test_a_run_page_links_to_the_review_and_folds_the_json(
    client: Client, service: FakeService
) -> None:
    submission, run = confirmed(client)
    originality(client, run, score=0.6, decision="review", **ADVICE)
    answered = MlRun.objects.filter(step="originality").latest("queued_at")
    admin_login(client, superuser())
    page = client.get(f"/admin/ml/mlrun/{answered.pk}/change/").content.decode()
    assert f"/admin/submissions/bagtoreview/{submission.pk}/review/" in page
    assert "Open the review page" in page
    assert "Needs a closer look" in page and "5 of 6 points look right" in page
    assert "<summary>Show the service&#x27;s full answer</summary>" in page
    assert page.index("Open the review page") < page.index("Show the service")


def test_an_assessment_page_shows_evidence_as_a_table(client: Client, service: FakeService) -> None:
    submission, run = confirmed(client)
    originality(client, run, score=0.6, decision="review", missing_slots=["front"])
    assessment = OriginalityAssessment.objects.filter(submission=submission).latest("created_at")
    admin_login(client, superuser())
    page = client.get(f"/admin/ml/originalityassessment/{assessment.pk}/change/").content.decode()
    assert "Open the review page" in page
    assert '<table class="samwab-evidence">' in page
    assert "<li>front</li>" in page
