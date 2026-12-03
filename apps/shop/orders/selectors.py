from uuid import UUID

from django.db.models import Prefetch, Q, QuerySet

from apps.inventory.pieces.models import Media
from apps.shop.orders.models import Order, OrderItem
from apps.users.accounts.models import User


def orders_of(user: User, *, role: str = "buyer", status: str = "") -> QuerySet[Order]:
    """A person's orders as buyer (default) or as the seller of a piece in them,
    newest first."""
    orders = (
        Order.objects.filter(items__seller=user).distinct()
        if role == "seller"
        else Order.objects.filter(buyer=user)
    )
    if status:
        orders = orders.filter(status=status)
    return _with_details(orders)


def order_for(user: User, order_id: UUID | str) -> Order | None:
    """One order the person bought, or sold a piece in; None for anyone else."""
    found = Order.objects.filter(Q(buyer=user) | Q(items__seller=user), pk=order_id).distinct()
    return _with_details(found).first()


def _with_details(orders: QuerySet[Order]) -> QuerySet[Order]:
    items = OrderItem.objects.select_related(
        "piece__brand", "piece__category", "piece__product_model", "piece__passport"
    ).prefetch_related(
        Prefetch("piece__photos", queryset=Media.objects.order_by("sort_order", "id"))
    )
    return orders.prefetch_related(
        Prefetch("items", queryset=items.order_by("position")), "payments__refunds", "shipments"
    )
