from django.urls import path

from apps.shop.orders.api.delivery_choices import DeliveryChoicesView
from apps.shop.orders.api.seller_views import SaleDetailView, SaleSentView, SalesView
from apps.shop.orders.api.views import (
    MyPiecesView,
    OrderCancelView,
    OrderCollectionView,
    OrderConfirmDeliveryView,
    OrderCourierView,
    OrderDetailView,
    OrderListView,
    OrderReturnView,
)

app_name = "orders"

urlpatterns = [
    # Build E37: what checkout offers now (no login).
    path("delivery-choices/", DeliveryChoicesView.as_view(), name="delivery_choices"),
    path("orders/", OrderListView.as_view(), name="list"),
    path("orders/<uuid:id>/", OrderDetailView.as_view(), name="detail"),
    path("orders/<uuid:id>/cancel/", OrderCancelView.as_view(), name="cancel"),
    path("orders/<uuid:id>/courier/", OrderCourierView.as_view(), name="courier"),
    # Build E34: collecting in person, delivery and returns.
    path("orders/<uuid:id>/collection/", OrderCollectionView.as_view(), name="collection"),
    path(
        "orders/<uuid:id>/confirm-delivery/",
        OrderConfirmDeliveryView.as_view(),
        name="confirm_delivery",
    ),
    path("orders/<uuid:id>/returns/", OrderReturnView.as_view(), name="returns"),
    # My Vault (build E33): the pieces she bought and still has.
    path("me/pieces/", MyPiecesView.as_view(), name="my_pieces"),
    # Build E75: a seller sends her sold bag herself ("Ship it").
    path("sell/sales/", SalesView.as_view(), name="seller_sales"),
    path("sell/sales/<uuid:id>/", SaleDetailView.as_view(), name="seller_sale"),
    path("sell/sales/<uuid:id>/sent/", SaleSentView.as_view(), name="seller_sale_sent"),
]
