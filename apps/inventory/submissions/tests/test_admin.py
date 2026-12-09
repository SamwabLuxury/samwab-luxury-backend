"""The sell flow in the admin (build E38): staff can look, nobody can change anything there."""

import pytest
from django.test import Client

from apps.intelligence.ml.models import MlModelVersion, MlRun
from apps.inventory.submissions.tests.helpers import (
    FakeService,
    draft,
    photo_ok,
    post_result,
    quality_result,
    upload,
)
from apps.users.accounts import roles
from apps.users.accounts.models import User
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db


def boss(client: Client) -> None:
    admin_login(client, User.objects.create_superuser("boss@samwab.com", "correct-horse-9"))


def a_checked_photo(client: Client) -> MlRun:
    submission = draft()
    submission.serial_code = "25123456"
    submission.save()
    assert upload(client, submission, "front").status_code == 201
    run = MlRun.objects.get()
    post_result(client, quality_result(str(run.pk), photo_ok(run.request["images"][0]["photo_id"])))
    return run


def test_staff_open_every_sell_flow_page(client: Client, service: FakeService) -> None:
    run = a_checked_photo(client)
    boss(client)
    pages = [
        "/admin/submissions/sellsubmission/",
        f"/admin/submissions/sellsubmission/{run.submission_id}/change/",
        "/admin/ml/mlrun/",
        f"/admin/ml/mlrun/{run.pk}/change/",
        "/admin/ml/mlmodelversion/",
        "/admin/ml/imageembedding/",
        f"/admin/ml/mlmodelversion/{MlModelVersion.objects.first().pk}/change/",  # type: ignore[union-attr]
    ]
    for page in pages:
        response = client.get(page)
        assert response.status_code == 200, page
    detail = client.get(f"/admin/submissions/sellsubmission/{run.submission_id}/change/")
    text = detail.content.decode()
    assert "Front" in text and "25123456" in text  # staff see the date code
    assert "1 jobs" in text


def test_nobody_adds_or_edits_submissions_or_jobs_in_the_admin(
    client: Client, service: FakeService
) -> None:
    run = a_checked_photo(client)
    boss(client)
    assert client.get("/admin/submissions/sellsubmission/add/").status_code == 403
    assert client.get("/admin/ml/mlrun/add/").status_code == 403
    response = client.post(
        f"/admin/submissions/sellsubmission/{run.submission_id}/change/", {"colour": "Red"}
    )
    assert response.status_code == 403


def test_reviewers_see_submissions_but_not_the_jobs(client: Client, service: FakeService) -> None:
    run = a_checked_photo(client)
    admin_login(client, make_staff("rev@samwab.com", roles.REVIEWER))
    assert client.get("/admin/submissions/sellsubmission/").status_code == 200
    assert client.get(f"/admin/ml/mlrun/{run.pk}/change/").status_code == 403
