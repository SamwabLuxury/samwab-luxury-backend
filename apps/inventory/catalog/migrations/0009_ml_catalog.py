"""E71: the ML catalog, so the sell flow can name the bag (the ML team, 24 Dec 2026).

The photo service identifies bags against 15 brands and 862 models
(``catalog/data/ml_catalog.csv``: brand_slug, brand_name, model_slug, model_name, with the
service's own slugs). A candidate only reaches the seller when its brand and model exist
here, so without these rows "Which model is it?" always said "No match found".

What it does, on the Bags category:
- each brand: found by its slug (or the alias: the service's ``dior`` is our
  ``christian-dior``), made if missing, switched on if it was retired;
- each model: found by brand and slug, made if missing (in Bags), switched on if retired.
  Names, categories and anything else staff set on existing rows are left alone.
Every change is in the audit log, one entry per brand, by the system. With no Bags category
(a fresh database) nothing happens. Going back removes only brands and models this migration
made and that nothing uses yet; it never retires anything again.
"""

import csv
from pathlib import Path
from typing import Any

from django.db import migrations
from django.db.models import ProtectedError

CATEGORY = "bags"
SOURCE = Path(__file__).resolve().parent.parent / "data" / "ml_catalog.csv"
ALIASES = {"dior": "christian-dior"}  # as in catalog/ml_slugs.py, fixed at this migration
BY = "migration catalog.0009"


def _rows() -> list[dict[str, str]]:
    with SOURCE.open(encoding="utf-8", newline="") as handle:
        return [{key: value.strip() for key, value in row.items()} for row in csv.DictReader(handle)]


def load(apps: Any, schema_editor: Any) -> None:
    Category = apps.get_model("catalog", "Category")
    Brand = apps.get_model("catalog", "Brand")
    ProductModel = apps.get_model("catalog", "ProductModel")
    AuditEvent = apps.get_model("audit", "AuditEvent")

    bags = Category.objects.filter(slug=CATEGORY).first()
    if bags is None:
        return  # a fresh database: staff add categories first
    by_brand: dict[str, list[dict[str, str]]] = {}
    names: dict[str, str] = {}
    for row in _rows():
        by_brand.setdefault(row["brand_slug"], []).append(row)
        names.setdefault(row["brand_slug"], row["brand_name"])

    for theirs, rows in by_brand.items():
        brand = (
            Brand.objects.filter(slug=theirs).first()
            or Brand.objects.filter(slug=ALIASES.get(theirs, theirs)).first()
        )
        changes: dict[str, Any] = {"by": BY}
        if brand is None:
            brand = Brand.objects.create(slug=theirs, name=names[theirs])
            changes["brand"] = "created"
        elif not brand.is_active:
            brand.is_active = True
            brand.save(update_fields=["is_active", "updated_at"])
            changes["brand"] = "switched on"
        existing = {design.slug: design for design in ProductModel.objects.filter(brand=brand)}
        made = [
            ProductModel(brand=brand, category=bags, slug=row["model_slug"], name=row["model_name"])
            for row in rows
            if row["model_slug"] not in existing
        ]
        ProductModel.objects.bulk_create(made)
        retired = [
            existing[row["model_slug"]].pk
            for row in rows
            if row["model_slug"] in existing and not existing[row["model_slug"]].is_active
        ]
        ProductModel.objects.filter(pk__in=retired).update(is_active=True)
        if made or retired or "brand" in changes:
            AuditEvent.objects.create(
                actor=None,
                action="catalog.brand.ml_catalog_loaded",
                object_type="catalog.brand",
                object_id=brand.pk,
                changes={
                    **changes,
                    "models_created": [design.slug for design in made],
                    "models_switched_on": len(retired),
                },
            )


def unload(apps: Any, schema_editor: Any) -> None:
    Brand = apps.get_model("catalog", "Brand")
    ProductModel = apps.get_model("catalog", "ProductModel")
    AuditEvent = apps.get_model("audit", "AuditEvent")
    for event in AuditEvent.objects.filter(action="catalog.brand.ml_catalog_loaded"):
        made = event.changes.get("models_created", [])
        for design in ProductModel.objects.filter(brand_id=event.object_id, slug__in=made):
            try:
                design.delete()
            except ProtectedError:
                pass  # already used: it stays
        if event.changes.get("brand") == "created":
            try:
                Brand.objects.filter(pk=event.object_id).delete()
            except ProtectedError:
                pass


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0008_bags_photo_checklist"),
        ("audit", "0002_append_only_trigger"),
    ]

    operations = [migrations.RunPython(load, unload)]
