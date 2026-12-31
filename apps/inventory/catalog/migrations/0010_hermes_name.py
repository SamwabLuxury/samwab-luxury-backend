"""E73: the brand ``hermes`` is named Hermès again (found 24 Dec 2026).

Production's brand with the slug ``hermes`` was named "Bvlgari" (a slip in the admin,
before E71). E71's catalog keeps the names staff set, so every Hermès model (Birkin, Kelly,
Constance…) read "Bvlgari …" to sellers. A slug never changes, so the name is put right.

Only when the name is still "Bvlgari": a name staff set since is left alone. No piece moves:
if a piece under this brand really is Bvlgari, staff move it (the audit entry lists every
piece on the brand, so they can check). Going back puts "Bvlgari" back on this brand only.
"""

from typing import Any

from django.db import migrations

WRONG = "Bvlgari"
RIGHT = "Hermès"
ACTION = "catalog.brand.renamed"


def rename(apps: Any, schema_editor: Any) -> None:
    Brand = apps.get_model("catalog", "Brand")
    Piece = apps.get_model("pieces", "Piece")
    AuditEvent = apps.get_model("audit", "AuditEvent")
    brand = Brand.objects.filter(slug="hermes", name=WRONG).first()
    if brand is None:
        return
    brand.name = RIGHT
    brand.save(update_fields=["name", "updated_at"])
    pieces = [
        {"id": str(piece.pk), "title": piece.title}
        for piece in Piece.objects.filter(brand=brand).order_by("title")
    ]
    AuditEvent.objects.create(
        actor=None,
        action=ACTION,
        object_type="catalog.brand",
        object_id=brand.pk,
        changes={
            "by": "migration catalog.0010",
            "name": {"from": WRONG, "to": RIGHT},
            "pieces_to_check": pieces,
        },
    )


def unrename(apps: Any, schema_editor: Any) -> None:
    Brand = apps.get_model("catalog", "Brand")
    AuditEvent = apps.get_model("audit", "AuditEvent")
    done = AuditEvent.objects.filter(action=ACTION, changes__by="migration catalog.0010")
    for event in done:
        Brand.objects.filter(pk=event.object_id, name=RIGHT).update(name=WRONG)


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0009_ml_catalog"),
        ("pieces", "0001_initial"),
        ("audit", "0002_append_only_trigger"),
    ]

    operations = [migrations.RunPython(rename, unrename)]
