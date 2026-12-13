"""E49 (D138): the bags photo checklist of the new sell flow (Figma "14 · Sell · Phase 2", S3).

Eleven shots, nine needed and two optional, in the Figma's order and words. Sellers photograph
these slots (sell flow, E38); staff intake uses the same checklist. The codes are the ones to
share with the photo service (Hibatullahi), so both sides name the slots alike.

Careful with what staff may already have made in the admin ("Photo checklists"):
- no active Bags checklist: this one is added and put into use;
- an active one with exactly these codes: nothing changes;
- an active one with other shots: this one is added as a **draft**, for staff to compare and
  put into use in the admin. Theirs keeps working.
Every change is recorded in the audit log, by the system (no person). Going back removes only a
checklist this migration added and that nobody has used.
"""

from typing import Any

from django.db import migrations, transaction
from django.db.models import Max, ProtectedError

CATEGORY = "bags"
WHOLE, CLOSE = 2000, 1500

# code, name, instructions (the Figma's), required, public, what an optional shot adds, min edge
SHOTS = (
    ("front", "Front", "Whole bag, straight on.", True, True, "", WHOLE),
    ("back", "Back", "Whole bag, straight on.", True, True, "", WHOLE),
    ("side", "Side", "One end, the full height, straight on.", True, True, "", WHOLE),
    ("base", "Base", "Flat on the table, from above.", True, True, "", WHOLE),
    ("inside", "Inside", "Open, lining and pockets.", True, True, "", WHOLE),
    ("brand_stamp", "Brand stamp", "Close, so every letter reads.", True, True, "", CLOSE),
    (
        "date_code",
        "Date code",
        "Inside, in focus; or tell us there isn’t one.",
        True,
        False,  # a serial code is never shown on the listing
        "",
        CLOSE,
    ),
    ("hardware", "Hardware", "Clasp or lock, close.", True, True, "", CLOSE),
    ("stitching", "Stitching", "One seam, close.", True, True, "", CLOSE),
    (
        "corners_wear",
        "Corners and wear",
        "Each corner and any wear, close.",
        False,
        True,
        "Shows wear honestly, so buyers ask less.",
        CLOSE,
    ),
    (
        "what_came_with_it",
        "What came with it",
        "Dust bag, box, card: everything together.",
        False,
        True,
        "A full set sells for more.",
        WHOLE,
    ),
)
CODES = {shot[0] for shot in SHOTS}
LABEL = "catalog.captureprotocol"


def _record(AuditEvent: Any, verb: str, protocol: Any, changes: dict[str, Any]) -> None:
    AuditEvent.objects.create(
        actor=None,
        action=f"{LABEL}.{verb}",
        object_type=LABEL,
        object_id=protocol.pk,
        changes={**changes, "by": "migration catalog.0008"},
    )


def add_bags_checklist(apps: Any, schema_editor: Any) -> None:
    Category = apps.get_model("catalog", "Category")
    CaptureProtocol = apps.get_model("catalog", "CaptureProtocol")
    CaptureShot = apps.get_model("catalog", "CaptureShot")
    AuditEvent = apps.get_model("audit", "AuditEvent")

    bags = Category.objects.filter(slug=CATEGORY).first()
    if bags is None:
        return  # a fresh database: staff add categories first
    scope = CaptureProtocol.objects.filter(category=bags, product_model__isnull=True)
    active = scope.filter(status="active").first()
    if active is not None and set(active.shots.values_list("code", flat=True)) == CODES:
        return

    version = (scope.aggregate(latest=Max("version"))["latest"] or 0) + 1
    protocol = CaptureProtocol.objects.create(category=bags, version=version, status="draft")
    for order, (code, name, how, required, public, benefit, edge) in enumerate(SHOTS, start=1):
        CaptureShot.objects.create(
            protocol=protocol,
            code=code,
            name=name,
            kind="photo",
            instrument="phone",
            instructions=how,
            is_required=required,
            sort_order=order,
            is_public=public,
            seller_benefit=benefit,
            min_long_edge=edge,
        )
    _record(AuditEvent, "created", protocol, {"version": version, "shots": len(SHOTS)})

    if active is None:
        protocol.status = "active"
        protocol.save(update_fields=["status", "updated_at"])
        _record(AuditEvent, "activated", protocol, {"status": {"from": "draft", "to": "active"}})


def remove_bags_checklist(apps: Any, schema_editor: Any) -> None:
    """Undo only a checklist this migration added and that no sell submission has used."""
    CaptureProtocol = apps.get_model("catalog", "CaptureProtocol")
    AuditEvent = apps.get_model("audit", "AuditEvent")
    made = AuditEvent.objects.filter(
        action=f"{LABEL}.created", changes__by="migration catalog.0008"
    ).values_list("object_id", flat=True)
    for protocol in CaptureProtocol.objects.filter(pk__in=list(made)):
        try:
            with transaction.atomic():
                protocol.shots.all().delete()  # sell photos protect a used shot
                protocol.delete()  # and sell submissions a used checklist
        except ProtectedError:
            continue


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0007_remove_old_bag_category"),
        ("audit", "0002_append_only_trigger"),
    ]

    operations = [migrations.RunPython(add_bags_checklist, remove_bags_checklist)]
