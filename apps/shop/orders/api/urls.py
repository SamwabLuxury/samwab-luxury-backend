from django.urls import path

from apps.shop.orders.api.views import (
    MyPiecesView,
    OrderCancelView,
    OrderCourierView,
    OrderDetailView,
    OrderListView,
)

app_name = "orders"

urlpatterns = [
    path("orders/", OrderListView.as_view(), name="list"),
    path("orders/<uuid:id>/", OrderDetailView.as_view(), name="detail"),
    path("orders/<uuid:id>/cancel/", OrderCancelView.as_view(), name="cancel"),
    path("orders/<uuid:id>/courier/", OrderCourierView.as_view(), name="courier"),
    # My Vault (build E33): the pieces she bought and still has.
    path("me/pieces/", MyPiecesView.as_view(), name="my_pieces"),
]
