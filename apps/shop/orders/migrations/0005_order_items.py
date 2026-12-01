"""Build E27, step 1 of 3: order items appear; the per-piece columns of orders may
be empty for now (step 3 removes them). Kept apart from the data copy (step 2) so
PostgreSQL never changes a table that has rows waiting for their checks."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import apps.platform.core.ids


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0004_tax_calculation_id"),
        ("listings", "0006_listing_sold_at"),
        ("pieces", "0004_stock_code"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Order items take the name "sales" for the pieces a person sold.
        migrations.AlterField(
            model_name="order",
            name="seller",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="sales_before_e27",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name="OrderItem",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=apps.platform.core.ids.new_uuid,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "position",
                    models.PositiveSmallIntegerField(help_text="Its place in the bag, from 1."),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("house_sale", "House sale"),
                            ("consignment_sale", "Consignment sale"),
                            ("vault_trade", "Vault trade"),
                        ],
                        max_length=20,
                    ),
                ),
                ("price_minor", models.PositiveBigIntegerField()),
                ("commission_bps", models.PositiveIntegerField(default=0)),
                ("commission_minor", models.PositiveBigIntegerField(default=0)),
                ("seller_share_minor", models.PositiveBigIntegerField()),
                ("holds_listing", models.BooleanField(default=True, editable=False)),
                (
                    "order",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="items",
                        to="orders.order",
                    ),
                ),
                (
                    "listing",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="order_items",
                        to="listings.listing",
                    ),
                ),
                (
                    "piece",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="order_items",
                        to="pieces.piece",
                    ),
                ),
                (
                    "seller",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="sales",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"db_table": "order_items", "ordering": ("order", "position")},
        ),
        migrations.AddField(
            model_name="order",
            name="subtotal_minor",
            field=models.PositiveBigIntegerField(
                null=True, help_text="The pieces' prices added up."
            ),
        ),
        # The per-piece columns may be empty from here, so undoing step 3 can bring
        # them back before step 2's undo fills them in again.
        migrations.AlterField(
            model_name="order",
            name="kind",
            field=models.CharField(
                blank=True,
                choices=[
                    ("house_sale", "House sale"),
                    ("consignment_sale", "Consignment sale"),
                    ("vault_trade", "Vault trade"),
                ],
                default="",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="order",
            name="listing",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="orders",
                to="listings.listing",
            ),
        ),
        migrations.AlterField(
            model_name="order",
            name="piece",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="orders",
                to="pieces.piece",
            ),
        ),
        migrations.AlterField(
            model_name="order",
            name="item_minor",
            field=models.PositiveBigIntegerField(null=True),
        ),
        migrations.AlterField(
            model_name="order",
            name="seller_share_minor",
            field=models.PositiveBigIntegerField(null=True),
        ),
    ]
