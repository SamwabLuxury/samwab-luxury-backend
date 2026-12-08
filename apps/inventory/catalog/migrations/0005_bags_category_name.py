"""E37 (decision D101): the shop's bags category is called "Bags".

On the live site the active category with the slug ``bags`` was named "Serpenti
Forever" by mistake (a design's name typed as the category's). This renames it, but
only while its name is still exactly "Serpenti Forever": a name staff have already
fixed by hand is left alone, and so is everything else (the inactive "Bag" category
included). The change is recorded in the audit log, made by the system (no person).

Going back leaves the name as it is: nobody wants the wrong name back.
"""

from typing import Any

from django.db import migrations

SLUG = "bags"
WRONG = "Serpenti Forever"
RIGHT = "Bags"


def rename_bags(apps: Any, schema_editor: Any) -> None:
    Category = apps.get_model("catalog", "Category")
    AuditEvent = apps.get_model("audit", "AuditEvent")
    category = Category.objects.filter(slug=SLUG, name=WRONG).first()
    if category is None:
        return
    category.name = RIGHT
    category.save(update_fields=["name", "updated_at"])
    AuditEvent.objects.create(
        actor=None,
        action="catalog.category.changed",
        object_type="catalog.category",
        object_id=category.pk,
        changes={"name": {"from": WRONG, "to": RIGHT}, "by": "migration catalog.0005"},
    )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0004_alter_captureprotocol_options_and_more"),
        ("audit", "0002_append_only_trigger"),
    ]

    operations = [migrations.RunPython(rename_bags, migrations.RunPython.noop, elidable=True)]
