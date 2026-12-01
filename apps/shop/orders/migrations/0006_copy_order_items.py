"""Build E27, step 2 of 3: every order made before E27 had one piece; it becomes
that order's one item. The pieces' total becomes the order's subtotal, and the
"how did you hear about us" answers move to the new list. Undoing copies back."""

from typing import Any

from django.db import migrations

# Old answers (the listing's owner list) -> checkout's new list (Figma, 1 Dec).
SOURCES = {
    "search": "search",
    "social": "other",
    "referral": "friend",
    "whatsapp": "whatsapp",
    "event": "other",
    "marketplace": "other",
    "other": "other",
}
CLOSED = ("cancelled", "refunded")


def forward(apps: Any, schema_editor: Any) -> None:
    Order = apps.get_model("orders", "Order")
    OrderItem = apps.get_model("orders", "OrderItem")
    for order in Order.objects.all().iterator():
        OrderItem.objects.create(
            order=order,
            position=1,
            kind=order.kind or "house_sale",
            listing_id=order.listing_id,
            piece_id=order.piece_id,
            seller_id=order.seller_id,
            price_minor=order.item_minor,
            commission_bps=order.commission_bps,
            commission_minor=order.commission_minor,
            seller_share_minor=order.seller_share_minor,
            holds_listing=order.status not in CLOSED,
        )
        order.subtotal_minor = order.item_minor
        order.acquisition_source = SOURCES.get(order.acquisition_source, "")
        order.save(update_fields=["subtotal_minor", "acquisition_source"])


def backward(apps: Any, schema_editor: Any) -> None:
    Order = apps.get_model("orders", "Order")
    OrderItem = apps.get_model("orders", "OrderItem")
    for order in Order.objects.all().iterator():
        items = list(OrderItem.objects.filter(order=order).order_by("position"))
        if len(items) != 1:
            raise RuntimeError(
                f"Order {order.order_number} has {len(items)} pieces; "
                "orders before build E27 had exactly one, so it cannot be undone."
            )
        item = items[0]
        order.kind = item.kind
        order.listing_id = item.listing_id
        order.piece_id = item.piece_id
        order.seller_id = item.seller_id
        order.item_minor = item.price_minor
        order.commission_bps = item.commission_bps
        order.commission_minor = item.commission_minor
        order.seller_share_minor = item.seller_share_minor
        order.save()
    OrderItem.objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("orders", "0005_order_items")]

    operations = [migrations.RunPython(forward, backward)]
