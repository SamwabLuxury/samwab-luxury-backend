"""Thresholds version 1 (build E41): shadow mode on, so staff decide every bag.

The levels are a starting point for staff to tune in the admin (a change is a new
version): at or above 0.90 the model would accept, below 0.30 it would decline.
"""

from decimal import Decimal

from django.db import migrations
from django.utils import timezone

BANDS = [{"from": 0.9, "label": "Strong match"}, {"from": 0.75, "label": "Good match"}]


def first(apps, schema_editor):
    Thresholds = apps.get_model("ml", "OriginalityThresholdSet")
    if Thresholds.objects.exists():
        return
    from apps.platform.core.ids import new_uuid

    Thresholds.objects.create(
        id=new_uuid(),
        version=1,
        effective_from=timezone.now(),
        accept_at=Decimal("0.9000"),
        decline_below=Decimal("0.3000"),
        shadow_mode=True,
        confidence_bands=BANDS,
        note="Launch: shadow mode, staff decide every bag.",
    )


def remove(apps, schema_editor):
    apps.get_model("ml", "OriginalityThresholdSet").objects.filter(version=1).delete()


class Migration(migrations.Migration):
    dependencies = [("ml", "0003_originality")]

    operations = [migrations.RunPython(first, remove)]
