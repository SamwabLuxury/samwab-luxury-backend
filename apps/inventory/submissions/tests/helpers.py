"""A bags category with an active photo list, sellers, photo files and a fake photo service."""

import io
import json
from dataclasses import dataclass, field
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image

from apps.intelligence.ml import client as ml_client
from apps.intelligence.ml.client import Answer
from apps.inventory.catalog.enums import Instrument, ProtocolStatus, ShotKind
from apps.inventory.catalog.models import (
    Brand,
    CaptureProtocol,
    CaptureShot,
    Category,
    ProductModel,
)
from apps.inventory.submissions.models import SellSubmission
from apps.users.accounts.models import User
from apps.users.addresses.tests.helpers import make_user

SELL = "/api/v1/sell/submissions/"
WEBHOOK = "/webhooks/ml/"
SECRET = "test-ml-secret"  # noqa: S105 (a test value)
CALLBACK = "https://api.example.test/webhooks/ml/"


def bags() -> Category:
    category, _ = Category.objects.get_or_create(
        slug="bags", defaults={"name": "Bags", "sort_order": 1}
    )
    return category


def chanel_flap() -> ProductModel:
    brand, _ = Brand.objects.get_or_create(slug="chanel", defaults={"name": "Chanel"})
    design, _ = ProductModel.objects.get_or_create(
        brand=brand, slug="classic-flap-medium", category=bags(), defaults={"name": "Classic Flap"}
    )
    return design


def bags_protocol() -> CaptureProtocol:
    """Front and heat stamp required, box optional, and a scale reading (staff only)."""
    found = CaptureProtocol.objects.filter(category=bags(), status=ProtocolStatus.ACTIVE).first()
    if found is not None:
        return found
    protocol = CaptureProtocol.objects.create(
        category=bags(), version=1, status=ProtocolStatus.DRAFT
    )
    shots = [
        ("front", "Front", True, "", 2000, 1),
        ("heat_stamp", "Heat stamp close-up", True, "", 1500, 2),
        ("box", "Box and dust bag", False, "A complete set raises your price range.", 2000, 3),
    ]
    for code, name, required, benefit, edge, order in shots:
        CaptureShot.objects.create(
            protocol=protocol,
            code=code,
            name=name,
            kind=ShotKind.PHOTO,
            instrument=Instrument.PHONE,
            is_required=required,
            seller_benefit=benefit,
            min_long_edge=edge,
            sort_order=order,
            instructions=f"Photograph the {name.lower()}.",
        )
    CaptureShot.objects.create(
        protocol=protocol,
        code="weight",
        name="Weight",
        kind=ShotKind.READING,
        instrument=Instrument.SCALE,
        sort_order=9,
    )
    protocol.status = ProtocolStatus.ACTIVE
    protocol.save()
    return protocol


def seller(email: str = "seller@example.com") -> User:
    return make_user(email)


def unverified(email: str = "new@example.com") -> User:
    return User.objects.create_user(email, "correct-horse-battery-9")


def draft(who: User | None = None, **fields: Any) -> SellSubmission:
    from apps.inventory.submissions import services

    bags_protocol()
    design = chanel_flap()
    return services.start_submission(
        who or seller(),
        category=bags(),
        claimed_brand=design.brand,
        claimed_product_model=design,
        **fields,
    )


def jpeg(
    width: int = 2400, height: int = 1800, colour: tuple[int, int, int] = (120, 80, 40)
) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(out, "JPEG", quality=80)
    return out.getvalue()


def heic(width: int = 2400, height: int = 1800) -> bytes:
    from pillow_heif import from_pillow

    out = io.BytesIO()
    from_pillow(Image.new("RGB", (width, height), (30, 60, 90))).save(out, quality=60)
    return out.getvalue()


def upload(
    client: Client,
    submission: SellSubmission,
    slot: str,
    data: bytes | None = None,
    name: str = "IMG_0001.jpg",
) -> Any:
    client.force_login(submission.seller)
    file = SimpleUploadedFile(name, data if data is not None else jpeg(), "image/jpeg")
    return client.post(f"{SELL}{submission.pk}/photos/", {"slot": slot, "photo": file})


@dataclass
class FakeService:
    """Stands in for the photo service: records every job and answers 202."""

    sent: list[dict[str, Any]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    answer: Answer = field(default_factory=lambda: Answer(202, {"status": "accepted"}))
    unreachable: bool = False
    timeouts: list[float] = field(default_factory=list)
    pings: list[str] = field(default_factory=list)

    def __call__(self, url: str, body: bytes, headers: dict[str, str], timeout: float) -> Answer:
        if self.unreachable:
            raise OSError("connection refused")
        self.timeouts.append(timeout)
        self.sent.append({"url": url, **json.loads(body)})
        self.headers.append({**headers, "_body": body.decode()})
        return self.answer


def post_result(client: Client, result: dict[str, Any], secret: str = SECRET) -> Any:
    body = ml_client.encode(result)
    return client.post(
        WEBHOOK,
        data=body,
        content_type="application/json",
        headers={"X-Samwab-Signature": ml_client.sign(body, secret)},
    )


def quality_result(run_id: str, *photos: dict[str, Any], status: str = "done") -> dict[str, Any]:
    return {
        "run_id": run_id,
        "step": "quality",
        "status": status,
        "model_versions": {"quality_gate": "qg-1.0.0", "slot_checker": "clip-zs-1.0.0"},
        "photos": list(photos),
    }


def photo_ok(photo_id: Any, phash: str = "8f0f3c3c0e0e1f1f", **extra: Any) -> dict[str, Any]:
    return {
        "photo_id": str(photo_id),
        "quality_status": "ok",
        "metrics": {"long_edge": 2400, "blur": 140.0, "phash": phash, "sha256": "x"},
        **extra,
    }


def photo_retake(photo_id: Any, reason: str) -> dict[str, Any]:
    return {
        "photo_id": str(photo_id),
        "quality_status": "retake",
        "quality_reason": reason,
        "metrics": {"blur": 12.0},
    }
