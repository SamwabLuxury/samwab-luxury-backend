"""Sell flow step 3 (build E40): the bag is identified, she confirms the design, and her
photos' fingerprints are kept.

ML handoff: ``image_embeddings``, ``POST /sell/submissions/{id}/identification/``;
the 9 Dec additions (Part A6): fingerprints only for overall views, stored with their
model, and fake mode's 8-number vectors never stored.
"""

from typing import Any

import pytest
from django.test import Client

from apps.intelligence.ml.models import ImageEmbedding, MlRun
from apps.inventory.catalog.models import ProductModel
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.inventory.submissions.tests.helpers import (
    SELL,
    FakeService,
    bags,
    chanel_flap,
    draft,
    jpeg,
    photo_ok,
    post_result,
    quality_result,
    upload,
)
from apps.platform.audit.models import AuditEvent

pytestmark = pytest.mark.django_db


def checking(client: Client) -> tuple[SellSubmission, list[SubmissionPhoto], MlRun]:
    """A bag whose two required photos passed and whose check has started."""
    submission = draft()
    photos = []
    for slot, colour, phash in (
        ("front", (1, 1, 1), "1111111111111111"),
        ("heat_stamp", (2, 2, 2), "2222222222222222"),
    ):
        assert upload(client, submission, slot, jpeg(colour=colour)).status_code == 201
        photo = SubmissionPhoto.objects.get(submission=submission, capture_shot__code=slot)
        run = MlRun.objects.get(request__images__0__photo_id=str(photo.pk))
        post_result(client, quality_result(str(run.pk), photo_ok(photo.pk, phash)))
        photos.append(photo)
    client.force_login(submission.seller)
    assert client.post(f"{SELL}{submission.pk}/check/").status_code == 200
    return submission, photos, MlRun.objects.get(step="identify")


def identified(
    client: Client, run: MlRun, *, embeddings: list[dict[str, Any]] | None = None, **extra: Any
) -> Any:
    return post_result(
        client,
        {
            "run_id": str(run.pk),
            "step": "identify",
            "status": "done",
            "model_versions": {"embedder": "dinov2:dinov2-small", "reference_index": "ref-1"},
            "candidates": [
                {"brand": "chanel", "product_model": "classic-flap-medium", "similarity": 0.83}
            ],
            "claimed_rank": 1,
            "embeddings": embeddings or [],
            **extra,
        },
    )


def vector(length: int = 768, value: float = 0.01) -> list[float]:
    return [value] * length


# ---------- fingerprints ----------


def test_real_fingerprints_are_kept_with_their_model(client: Client, service: FakeService) -> None:
    _, (front, stamp), run = checking(client)

    identified(
        client,
        run,
        embeddings=[
            {"photo_id": str(front.pk), "model": "dinov2:dinov2-small", "vector": vector()},
            {"photo_id": str(stamp.pk), "model": "dinov2:dinov2-small", "vector": vector(8)},
        ],
    )

    [kept] = ImageEmbedding.objects.all()
    assert kept.submission_photo == front
    assert (kept.model, kept.dimensions, kept.region, kept.is_reference) == (
        "dinov2:dinov2-small",
        768,
        "whole",
        False,
    )
    assert len(kept.vector) == 768
    assert kept.ml_run == run


def test_fake_mode_short_vectors_are_never_stored(client: Client, service: FakeService) -> None:
    _, (front, _), run = checking(client)
    identified(
        client, run, embeddings=[{"photo_id": str(front.pk), "model": "fake", "vector": vector(8)}]
    )
    assert not ImageEmbedding.objects.exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"model": "dinov2", "vector": [*vector(767), "x"]},
        {"model": "dinov2", "vector": [*vector(767), True]},
        {"model": "dinov2", "vector": "not a list"},
        {"model": "", "vector": vector()},
    ],
)
def test_malformed_fingerprints_are_skipped(
    client: Client, service: FakeService, bad: dict[str, Any]
) -> None:
    _, (front, _), run = checking(client)
    response = identified(client, run, embeddings=[{"photo_id": str(front.pk), **bad}])
    assert response.status_code == 200
    assert not ImageEmbedding.objects.exists()


def test_a_result_with_infinity_or_nan_is_refused(client: Client, service: FakeService) -> None:
    from apps.intelligence.ml.client import sign

    _, (front, _), run = checking(client)
    body = (
        f'{{"run_id": "{run.pk}", "status": "done", "step": "identify", "embeddings": '
        f'[{{"photo_id": "{front.pk}", "model": "m", "vector": [Infinity]}}]}}'
    ).encode()
    response = client.post(
        "/webhooks/ml/",
        data=body,
        content_type="application/json",
        headers={"X-Samwab-Signature": sign(body, "test-ml-secret")},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "ml_result_not_understood"
    run.refresh_from_db()
    assert run.status == "running" or run.status == "queued"


def test_fingerprints_for_photos_not_in_the_job_are_ignored(
    client: Client, service: FakeService
) -> None:
    _, _, run = checking(client)
    other = draft()
    upload(client, other, "front")
    stranger = SubmissionPhoto.objects.get(submission=other)
    identified(
        client, run, embeddings=[{"photo_id": str(stranger.pk), "model": "m", "vector": vector()}]
    )
    assert not ImageEmbedding.objects.exists()


def test_a_newer_fingerprint_from_the_same_model_replaces_the_old(
    client: Client, service: FakeService, settings: Any
) -> None:
    settings.ML_EMBEDDING_DIMENSIONS = 4
    submission, (front, _), run = checking(client)
    identified(
        client, run, embeddings=[{"photo_id": str(front.pk), "model": "m", "vector": vector(4)}]
    )
    again = MlRun.objects.create(
        submission=submission, step="identify", request={"images": [{"photo_id": str(front.pk)}]}
    )
    identified(
        client,
        again,
        embeddings=[{"photo_id": str(front.pk), "model": "m", "vector": vector(4, 0.5)}],
    )
    [kept] = ImageEmbedding.objects.all()
    assert kept.vector == [0.5] * 4
    assert kept.ml_run == again


# ---------- what she sees, and confirming ----------


def test_she_is_asked_to_confirm_the_suggested_design(client: Client, service: FakeService) -> None:
    submission, _, run = checking(client)
    identified(client, run)

    body = client.get(f"{SELL}{submission.pk}/status/").json()["identification"]

    assert body["needs_confirmation"] is True
    assert body["confirmed"] is None
    assert body["candidates"][0]["product_model"]["slug"] == "classic-flap-medium"


def test_she_confirms_the_suggestion(client: Client, service: FakeService) -> None:
    submission, _, run = checking(client)
    identified(client, run)

    response = client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "classic-flap-medium"},
        content_type="application/json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["identification"]["needs_confirmation"] is False
    assert body["identification"]["confirmed"] == {
        "brand": {"slug": "chanel", "name": "Chanel"},
        "product_model": {"slug": "classic-flap-medium", "name": "Classic Flap"},
    }
    submission.refresh_from_db()
    assert submission.confirmed_product_model == chanel_flap()
    assert submission.confirmed_brand == chanel_flap().brand
    detail = client.get(f"{SELL}{submission.pk}/").json()
    assert detail["confirmed_product_model"]["slug"] == "classic-flap-medium"
    assert AuditEvent.objects.filter(
        object_id=str(submission.pk), action__endswith="changed"
    ).exists()


def test_she_corrects_it_to_another_design_of_her_category(
    client: Client, service: FakeService
) -> None:
    submission, _, run = checking(client)
    identified(client, run)
    boy = ProductModel.objects.create(
        brand=chanel_flap().brand, category=bags(), slug="boy-bag", name="Boy Bag"
    )

    response = client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "boy-bag"},
        content_type="application/json",
    )

    assert response.status_code == 200
    submission.refresh_from_db()
    assert submission.confirmed_product_model == boy
    assert submission.claimed_product_model == chanel_flap()  # what she first said stays


def test_a_design_from_another_category_or_unknown_is_refused(
    client: Client, service: FakeService
) -> None:
    from apps.inventory.catalog.tests.helpers import make_category

    submission, _, run = checking(client)
    identified(client, run)
    ProductModel.objects.create(
        brand=chanel_flap().brand, category=make_category("Watches"), slug="j12", name="J12"
    )
    url = f"{SELL}{submission.pk}/identification/"
    other = client.post(
        url, data={"brand": "chanel", "product_model": "j12"}, content_type="application/json"
    )
    assert other.json()["code"] == "design_not_in_category"
    unknown = client.post(
        url, data={"brand": "chanel", "product_model": "nope"}, content_type="application/json"
    )
    assert unknown.status_code == 400


def test_confirming_waits_for_the_check(client: Client, service: FakeService) -> None:
    submission = draft()
    chanel_flap()
    client.force_login(submission.seller)
    response = client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "classic-flap-medium"},
        content_type="application/json",
    )
    assert response.status_code == 409
    assert response.json()["code"] == "submission_locked"


def test_after_a_failed_identification_she_chooses_herself(
    client: Client, service: FakeService
) -> None:
    submission, _, run = checking(client)
    post_result(
        client,
        {
            "run_id": str(run.pk),
            "step": "identify",
            "status": "failed",
            "error": "reference_index_missing",
        },
    )
    body = client.get(f"{SELL}{submission.pk}/status/").json()["identification"]
    assert body == {
        "candidates": [],
        "claimed_rank": None,
        "suggested_brand": None,  # build E71: nothing to fill in after a failed run
        "confirmed": None,
        "needs_confirmation": True,
        "typed_model": None,
    }


def test_another_seller_cannot_confirm_my_bag(client: Client, service: FakeService) -> None:
    from apps.inventory.submissions.tests.helpers import seller

    submission, _, run = checking(client)
    identified(client, run)
    client.force_login(seller("other@example.com"))
    response = client.post(
        f"{SELL}{submission.pk}/identification/",
        data={"brand": "chanel", "product_model": "classic-flap-medium"},
        content_type="application/json",
    )
    assert response.status_code == 404
