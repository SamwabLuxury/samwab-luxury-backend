"""E48 (the lead, 11 Dec: "yes delete the old unused bag category").

The live database has an old, inactive category named "Bag" beside the real "Bags" (D101,
catalog.0005). This deletes it, but only while it is inactive, named exactly "Bag" and nothing
at all points at it (no pieces, designs, sub-categories, capture protocols, past sales or sell
submissions): anything in use is left alone. The deletion is recorded in the audit log, made by
the system (no person).

Going back does nothing: nobody wants the stray category back.
"""

from typing import Any

from django.db import migrations

NAME = "Bag"


def in_use(category: Any) -> bool:
    """Whether any row, of any kind, points at this category."""
    for field in category._meta.get_fields(include_hidden=True):
        if not (field.auto_created and not field.concrete and field.is_relation):
            continue
        related = field.related_model._base_manager
        if related.filter(**{field.field.name: category}).exists():
            return True
    return False


def remove_old_bag(apps: Any, schema_editor: Any) -> None:
    Category = apps.get_model("catalog", "Category")
    AuditEvent = apps.get_model("audit", "AuditEvent")
    for category in Category.objects.filter(name=NAME, is_active=False):
        if in_use(category):
            continue
        category_id, slug = category.pk, category.slug
        category.delete()
        AuditEvent.objects.create(
            actor=None,
            action="catalog.category.deleted",
            object_type="catalog.category",
            object_id=category_id,
            changes={"name": NAME, "slug": slug, "by": "migration catalog.0007"},
        )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0006_capture_shot_sell_fields"),
        ("audit", "0002_append_only_trigger"),
    ]

    operations = [migrations.RunPython(remove_old_bag, migrations.RunPython.noop, elidable=True)]
