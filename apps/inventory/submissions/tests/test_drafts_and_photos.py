"""Sell flow step 1 (build E38): a seller starts a draft and photographs her bag slot by slot.

ML handoff: ``sell_submissions``, ``submission_photos``, ``POST /sell/submissions/``,
``GET|PATCH /sell/submissions/{id}/``, ``GET …/shots/``, ``POST …/photos/``, and
changes 3 (``capture_shots.is_public``, ``seller_benefit``, ``min_long_edge``) and 4
(HEIC, the smallest long side, location data still removed).
"""

from typing import Any

import pytest
from django.db import connection
from django.test import Client

from apps.inventory.catalog.models import CaptureProtocol
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.inventory.submissions.tests.helpers import (
    SELL,
    FakeService,
    bags,
    bags_protocol,
    chanel_flap,
    draft,
    heic,
    jpeg,
    seller,
    unverified,
    upload,
)
from apps.platform.audit.models import AuditEvent

pytestmark = pytest.mark.django_db


def start(client: Client, who: Any, body: dict[str, Any], key: str = "sell-1") -> Any:
    client.force_login(who)
    return client.post(SELL, data=body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)


# ---------- starting a draft ----------


def test_a_seller_starts_a_draft_with_the_protocol_in_force(client: Client) -> None:
    protocol = bags_protocol()
    design = chanel_flap()

    response = start(
        client,
        seller(),
        {"category": "bags", "claimed_brand": "chanel", "claimed_product_model": design.slug},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["category"] == {"slug": "bags", "name": "Bags"}
    assert body["claimed_brand"] == {"slug": "chanel", "name": "Chanel"}
    assert body["claimed_product_model"]["slug"] == "classic-flap-medium"
    assert body["can_change"] is True
    assert body["has_serial_code"] is False
    submission = SellSubmission.objects.get(pk=body["id"])
    assert submission.capture_protocol == protocol
    assert AuditEvent.objects.filter(
        object_id=str(submission.pk), action__endswith="created"
    ).exists()


def test_the_house_is_taken_from_the_design_when_she_names_only_the_design() -> None:
    bags_protocol()
    design = chanel_flap()
    from apps.inventory.submissions import services

    submission = services.start_submission(seller(), category=bags(), claimed_product_model=design)
    assert submission.claimed_brand == design.brand


def test_an_unverified_email_cannot_start_selling(client: Client) -> None:
    bags_protocol()
    response = start(client, unverified(), {"category": "bags"})
    assert response.status_code == 422
    assert response.json()["code"] == "email_not_verified"


def test_a_category_without_a_photo_list_is_not_offered(client: Client) -> None:
    from apps.inventory.catalog.models import Category

    Category.objects.create(name="Watches", slug="watches")
    response = start(client, seller(), {"category": "watches"})
    assert response.status_code == 422
    assert response.json()["code"] == "category_not_offered"


def test_a_design_needs_its_house(client: Client) -> None:
    bags_protocol()
    chanel_flap()
    response = start(client, seller(), {"category": "bags", "claimed_product_model": "x"})
    assert response.status_code == 400
    assert response.json()["errors"][0]["field"] == "claimed_brand"


def test_a_design_from_another_category_is_refused() -> None:
    from apps.inventory.catalog.tests.helpers import make_category, make_product_model
    from apps.inventory.submissions import services
    from apps.inventory.submissions.exceptions import DesignNotInCategoryError

    bags_protocol()
    watch = make_product_model("Submariner", category=make_category("Watches"))
    with pytest.raises(DesignNotInCategoryError):
        services.start_submission(seller(), category=bags(), claimed_product_model=watch)


def test_starting_needs_a_request_key(client: Client) -> None:
    bags_protocol()
    client.force_login(seller())
    response = client.post(SELL, data={"category": "bags"}, content_type="application/json")
    assert response.status_code == 400


def test_another_sellers_draft_does_not_exist_for_her(client: Client) -> None:
    mine = draft()
    client.force_login(seller("someone@example.com"))
    assert client.get(f"{SELL}{mine.pk}/").status_code == 404
    assert client.get(f"{SELL}{mine.pk}/shots/").status_code == 404
    assert client.get(f"{SELL}{mine.pk}/status/").status_code == 404
    assert client.get(f"{SELL}not-a-uuid/").status_code == 404


def test_signed_out_visitors_are_asked_to_sign_in(client: Client) -> None:
    assert client.get(SELL).status_code == 401


def test_my_items_lists_only_my_submissions(client: Client) -> None:
    mine = draft()
    draft(seller("other@example.com"))
    client.force_login(mine.seller)
    rows = client.get(SELL).json()["results"]
    assert [row["id"] for row in rows] == [str(mine.pk)]


# ---------- details ----------


def test_she_changes_her_details_and_the_date_code_is_never_sent_back(client: Client) -> None:
    submission = draft()
    client.force_login(submission.seller)

    response = client.patch(
        f"{SELL}{submission.pk}/",
        data={
            "size_label": "Medium",
            "colour": "Black",
            "material": "Caviar leather",
            "production_year": 2019,
            "serial_code": " 25123456 ",
            "declared_condition": "excellent",
            "completeness": ["box", "dust_bag"],
        },
        content_type="application/json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["has_serial_code"] is True
    assert "serial_code" not in body
    assert "25123456" not in response.content.decode()
    assert body["completeness"] == ["dust_bag", "box"]
    submission.refresh_from_db()
    assert submission.serial_code == "25123456"
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT serial_code_enc FROM sell_submissions WHERE id = %s", [submission.pk.hex]
        )
        stored = cursor.fetchone()
    assert stored is None or "25123456" not in str(stored[0])
    changes = (
        AuditEvent.objects.filter(object_id=str(submission.pk), action__endswith="changed")
        .get()
        .changes
    )
    assert "serial_code" not in changes


def test_a_year_out_of_range_is_refused(client: Client) -> None:
    submission = draft()
    client.force_login(submission.seller)
    response = client.patch(
        f"{SELL}{submission.pk}/", data={"production_year": 1700}, content_type="application/json"
    )
    assert response.status_code == 400


# ---------- slots ----------


def test_the_slot_list_has_only_photos_in_order_with_what_optional_ones_add(
    client: Client,
) -> None:
    submission = draft()
    client.force_login(submission.seller)

    slots = client.get(f"{SELL}{submission.pk}/shots/").json()

    assert [slot["code"] for slot in slots] == ["front", "heat_stamp", "box"]
    assert [slot["is_required"] for slot in slots] == [True, True, False]
    assert slots[0]["benefit"] is None
    assert slots[2]["benefit"] == "A complete set raises your price range."
    assert slots[1]["min_long_edge"] == 1500
    assert all(slot["state"] == "missing" and slot["photo"] is None for slot in slots)


def test_new_capture_columns_have_safe_defaults() -> None:
    protocol = CaptureProtocol.objects.create(category=bags(), version=7)
    from apps.inventory.catalog.tests.helpers import make_shot

    shot = make_shot(protocol)
    assert shot.is_public is True
    assert shot.seller_benefit == ""
    assert shot.min_long_edge == 2000


# ---------- photos ----------


def test_a_photo_is_kept_cleaned_and_sent_for_its_quality_check(
    client: Client, service: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    submission = draft()

    with django_capture_on_commit_callbacks(execute=True):
        response = upload(client, submission, "front")

    assert response.status_code == 201
    body = response.json()
    assert body["code"] == "front"
    assert body["state"] == "checking"
    assert body["photo"]["quality_status"] == "pending"
    photo = SubmissionPhoto.objects.get()
    assert photo.stored_name.startswith(f"submissions/{submission.pk}/")
    assert "IMG_0001" not in photo.stored_name
    assert (photo.width, photo.height, photo.original_format) == (2400, 1800, "JPEG")

    [job] = service.sent
    assert job["url"] == "https://ml.example.test/v1/jobs"
    assert job["step"] == "quality"
    assert job["callback_url"] == "https://api.example.test/webhooks/ml/"
    assert job["images"] == [
        {
            "photo_id": str(photo.pk),
            "slot": "front",
            "url": job["images"][0]["url"],
            "min_long_edge": 2000,
        }
    ]
    assert job["images"][0]["url"].endswith(photo.stored_name)
    assert job["context"] == {
        "category": "bags",
        "claimed_brand": "chanel",
        "claimed_model": "classic-flap-medium",
        "department": job["context"]["department"],
        "production_year": None,
        "condition_grade": None,
        "size_label": None,
        "material": None,
        "accessories": [],
        "serial_code": None,
        "seller_account_age_days": 0,
        "seller_past_rejections": 0,
        # Build E51: true on every job (the lead, 14 Dec: the terms of use cover it).
        "training_consent": True,
    }


def test_the_job_is_signed_on_its_exact_bytes(
    client: Client, service: FakeService, django_capture_on_commit_callbacks: Any
) -> None:
    from apps.intelligence.ml.client import sign

    submission = draft()
    with django_capture_on_commit_callbacks(execute=True):
        upload(client, submission, "front")
    [headers] = service.headers
    assert headers["X-Samwab-Signature"] == sign(headers["_body"].encode(), "test-ml-secret")
    assert headers["_body"] == headers["_body"].replace(" ", "")  # compact JSON


def test_an_iphone_heic_photo_is_kept_as_a_jpeg(client: Client, service: FakeService) -> None:
    submission = draft()
    response = upload(client, submission, "front", heic(), name="IMG_0001.HEIC")
    assert response.status_code == 201
    photo = SubmissionPhoto.objects.get()
    assert photo.original_format == "HEIF"
    assert photo.stored_name.endswith(".jpg")


def test_a_photo_under_the_slots_smallest_long_side_is_refused(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    response = upload(client, submission, "front", jpeg(1600, 1200))
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "photo_too_small"
    assert "1,600" in body["detail"] and "2,000" in body["detail"]
    # The close-up slot needs only 1,500 pixels.
    assert upload(client, submission, "heat_stamp", jpeg(1600, 1200)).status_code == 201
    assert SubmissionPhoto.objects.count() == 1


def test_a_slot_not_on_her_list_is_refused(client: Client, service: FakeService) -> None:
    submission = draft()
    assert upload(client, submission, "weight").json()["code"] == "unknown_slot"
    assert upload(client, submission, "nope").json()["code"] == "unknown_slot"


def test_a_file_that_is_not_a_photo_is_refused(client: Client, service: FakeService) -> None:
    submission = draft()
    response = upload(client, submission, "front", b"%PDF-1.7 not a photo", name="x.pdf")
    assert response.status_code == 422
    assert response.json()["code"] == "photo_rejected"


def test_a_retake_replaces_the_current_photo_and_keeps_the_old_one(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    upload(client, submission, "front", jpeg(colour=(10, 10, 10)))
    upload(client, submission, "front", jpeg(colour=(200, 10, 10)))
    rows = list(SubmissionPhoto.objects.order_by("created_at"))
    assert [row.is_current for row in rows] == [False, True]


def test_her_training_consent_is_copied_at_upload(client: Client, service: FakeService) -> None:
    from apps.users.legal.enums import ConsentKind, DocumentKind
    from apps.users.legal.services import grant_consent
    from apps.users.legal.tests.helpers import publish

    submission = draft()
    publish(DocumentKind.PRIVACY_POLICY)
    grant_consent(submission.seller, ConsentKind.TRAINING_IMAGES)
    upload(client, submission, "front")
    submission.refresh_from_db()
    assert submission.training_consent is True


def test_without_the_service_configured_photos_wait_unsent(
    client: Client, django_capture_on_commit_callbacks: Any
) -> None:
    from apps.intelligence.ml.models import MlRun

    submission = draft()
    with django_capture_on_commit_callbacks(execute=True):
        assert upload(client, submission, "front").status_code == 201
    run = MlRun.objects.get()
    assert (run.status, run.attempts) == ("queued", 0)


def test_photos_and_details_are_locked_once_she_asks_for_the_check(
    client: Client, service: FakeService
) -> None:
    submission = draft()
    SellSubmission.objects.filter(pk=submission.pk).update(status=SubmissionStatus.CHECKING)
    assert upload(client, submission, "front").json()["code"] == "submission_locked"
    response = client.patch(
        f"{SELL}{submission.pk}/", data={"colour": "Red"}, content_type="application/json"
    )
    assert response.status_code == 409
    assert response.json()["code"] == "submission_locked"
