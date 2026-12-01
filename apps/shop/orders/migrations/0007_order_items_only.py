"""Build E27, step 3 of 3: the per-piece columns leave orders (they live on order
items now), and the database rules move with them."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("orders", "0006_copy_order_items")]

    operations = [
        migrations.RemoveConstraint(model_name="order", name="orders_one_pending_per_listing"),
        migrations.RemoveConstraint(model_name="order", name="orders_total_is_item_plus_tax"),
        migrations.RemoveConstraint(
            model_name="order", name="orders_seller_share_is_item_less_commission"
        ),
        migrations.RemoveField(model_name="order", name="commission_bps"),
        migrations.RemoveField(model_name="order", name="commission_minor"),
        migrations.RemoveField(model_name="order", name="item_minor"),
        migrations.RemoveField(model_name="order", name="kind"),
        migrations.RemoveField(model_name="order", name="listing"),
        migrations.RemoveField(model_name="order", name="piece"),
        migrations.RemoveField(model_name="order", name="seller"),
        migrations.RemoveField(model_name="order", name="seller_share_minor"),
        migrations.AlterField(
            model_name="order",
            name="subtotal_minor",
            field=models.PositiveBigIntegerField(help_text="The pieces' prices added up."),
        ),
        migrations.AlterField(
            model_name="order",
            name="acquisition_source",
            field=models.CharField(
                blank=True,
                choices=[
                    ("instagram", "Instagram"),
                    ("tiktok", "TikTok"),
                    ("ebay", "eBay"),
                    ("whatnot", "Whatnot"),
                    ("whatsapp", "WhatsApp"),
                    ("friend", "A friend"),
                    ("search", "Search"),
                    ("other", "Other"),
                ],
                help_text="Checkout's optional question: how did you hear about us?",
                max_length=30,
            ),
        ),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("total_minor", models.F("subtotal_minor") + models.F("tax_minor"))
                ),
                name="orders_total_is_subtotal_plus_tax",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderitem",
            constraint=models.UniqueConstraint(
                condition=models.Q(("holds_listing", True)),
                fields=("listing",),
                name="order_items_one_open_per_listing",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderitem",
            constraint=models.UniqueConstraint(
                fields=("order", "position"), name="order_items_one_per_position"
            ),
        ),
        migrations.AddConstraint(
            model_name="orderitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("seller_share_minor", models.F("price_minor") - models.F("commission_minor"))
                ),
                name="order_items_seller_share_is_price_less_commission",
            ),
        ),
    ]
