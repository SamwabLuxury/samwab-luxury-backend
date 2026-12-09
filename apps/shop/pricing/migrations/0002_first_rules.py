"""Price adjustment rules version 1 (build E42).

Starting values for staff to tune in the admin (a change is a new version):
grades against Excellent (New +15%, Very good -6%, Good -12%, Fair -25%); what comes
with the bag (box +3%, receipt +3%, dust bag +2%, authenticity card +2%, padlock
and keys +1%); sales from the last 365 days; at least 3 sales; rounded to $50.
"""

from django.db import migrations
from django.utils import timezone

GRADES = {"new": 1500, "excellent": 0, "very_good": -600, "good": -1200, "fair": -2500}
ITEMS = {"box": 300, "receipt": 300, "dust_bag": 200, "authenticity_card": 200, "padlock_keys": 100}


def first(apps, schema_editor):
    Rules = apps.get_model("pricing", "PriceAdjustmentRules")
    if Rules.objects.exists():
        return
    from apps.platform.core.ids import new_uuid

    Rules.objects.create(
        id=new_uuid(),
        version=1,
        effective_from=timezone.now(),
        grade_bps=GRADES,
        completeness_bps=ITEMS,
        window_days=365,
        min_sales=3,
        round_to_minor=5000,
        note="Launch: starting values for staff to tune.",
    )


def remove(apps, schema_editor):
    apps.get_model("pricing", "PriceAdjustmentRules").objects.filter(version=1).delete()


class Migration(migrations.Migration):
    dependencies = [("pricing", "0001_initial")]

    operations = [migrations.RunPython(first, remove)]
