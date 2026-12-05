from uuid import UUID

from django.db.models import Prefetch, Q, QuerySet

from apps.inventory.pieces.models import Media
from apps.shop.orders.models import Order, OrderItem, OrderRefund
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
    return orders.select_related("sent_back").prefetch_related(
        Prefetch("items", queryset=items.order_by("position")),
        "payments__refunds",
        "shipments",
        Prefetch(
            "refunds",
            queryset=OrderRefund.objects.select_related("money_back").prefetch_related("items"),
        ),
    )


# Orders whose pieces are hers (paid for and not given back): build E33, My Vault.
# A piece on its way back (return_requested) is still hers until checked in (E34).
OWNED_STATUSES = (
    "paid",
    "shipped",
    "delivered",
    "buyer_confirming",
    "return_requested",
    "completed",
    "stored",
)


def my_pieces(user: User) -> QuerySet[OrderItem]:
    """The pieces she bought and still has, newest first (build E33). A refunded piece
    drops out; one whose refund failed stays hers."""
    refunded = Q(refund__isnull=False) & ~Q(refund__money_back__status__in=("failed", "canceled"))
    return (
        OrderItem.objects.filter(order__buyer=user, order__status__in=OWNED_STATUSES)
        .exclude(refunded)
        .select_related(
            "order",
            "piece__brand",
            "piece__category",
            "piece__product_model",
            "piece__passport",
        )
        .prefetch_related(
            Prefetch("piece__photos", queryset=Media.objects.order_by("sort_order", "id")),
            Prefetch("order__shipments"),
        )
    )
