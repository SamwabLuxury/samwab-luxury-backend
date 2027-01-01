"""The seller's side of a sale she sends herself (build E75): "Ship it".

``GET /api/v1/sell/sales/`` her sales, newest first; ``GET /api/v1/sell/sales/{id}/`` one,
with where to send it while it still has to reach the buyer; ``POST …/sent/`` the courier
and tracking number once she has handed it over.
"""

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.platform.core.emails import photo_url
from apps.shop.orders import seller_shipping
from apps.shop.orders.api.serializers import SellerShipmentSerializer
from apps.shop.orders.models import Order
from apps.users.accounts.models import User


class SellerShipToSerializer(serializers.Serializer[dict[str, str]]):
    recipient_name = serializers.CharField()
    line1 = serializers.CharField()
    line2 = serializers.CharField(allow_blank=True)
    city = serializers.CharField()
    region = serializers.CharField(allow_blank=True)
    postal_code = serializers.CharField(allow_blank=True)
    country = serializers.CharField()


class SellerSaleSerializer(serializers.Serializer[Order]):
    """One sale of her bag, as she sees it. Never the buyer's email or phone."""

    id = serializers.UUIDField()
    order_number = serializers.CharField()
    state = serializers.ChoiceField(
        choices=("to_send", "sent", "delivered", "done", "cancelled"),
        help_text="to_send: send it by ship_by; sent: on its way; delivered: the buyer has "
        "it (12 hours to ask for a return); done: final; cancelled: refunded or closed.",
    )
    title = serializers.CharField()
    photo_url = serializers.CharField(allow_blank=True)
    sold_at = serializers.DateTimeField()
    ship_by = serializers.DateTimeField(allow_null=True)
    you_receive = serializers.DictField(help_text="Her share after Samwab's fee (Money).")
    ship_to = SellerShipToSerializer(
        allow_null=True,
        help_text="The buyer's name and address; only while it is to send or on its way.",
    )
    shipment = SellerShipmentSerializer(allow_null=True)
    delivered_at = serializers.DateTimeField(allow_null=True)

    def to_representation(self, order: Order) -> dict[str, Any]:
        seller: User = self.context["seller"]
        item = next(item for item in order.items.all() if item.seller_id == seller.pk)
        shipment = seller_shipping.sent_shipment(order)
        when = serializers.DateTimeField()
        share = order.money(item.seller_share_minor)
        return {
            "id": str(order.pk),
            "order_number": order.order_number,
            "state": seller_shipping.state(order),
            "title": item.piece.title,
            "photo_url": photo_url(item.piece),
            "sold_at": when.to_representation(order.paid_at) if order.paid_at else None,
            "ship_by": when.to_representation(order.ship_by) if order.ship_by else None,
            "you_receive": {"amount": share.amount_minor, "currency": share.currency},
            "ship_to": seller_shipping.ship_to(order),
            "shipment": SellerShipmentSerializer(shipment).data if shipment else None,
            "delivered_at": (
                when.to_representation(order.delivered_at) if order.delivered_at else None
            ),
        }


class MarkSentSerializer(serializers.Serializer[dict[str, Any]]):
    carrier = serializers.ChoiceField(
        choices=("ups", "fedex", "usps", "other"),
        help_text="The courier she booked; other needs carrier_name.",
    )
    carrier_name = serializers.CharField(required=False, allow_blank=True, max_length=40)
    tracking_number = serializers.CharField(max_length=60)


def _seller(request: Request) -> User:
    user = request.user
    assert isinstance(user, User)  # noqa: S101 (the default permission needs a sign-in)
    return user


def _answer(seller: User, order_id: Any) -> Response:
    sale = seller_shipping.her_sale(seller, order_id)
    return Response(SellerSaleSerializer(sale, context={"seller": seller}).data)


class SalesView(APIView):
    @extend_schema(
        summary="My sales to send",
        description="Her bags bought from her home (build E75), newest first: what each "
        "needs (`state`), the deadline, what she receives and, while it still has to reach "
        "the buyer, where to send it.",
        operation_id="sell_sales_list",
        tags=["Selling desk"],
        responses=SellerSaleSerializer(many=True),
    )
    def get(self, request: Request) -> Response:
        seller = _seller(request)
        sales = list(seller_shipping.her_sales(seller)[:100])
        context = {"seller": seller}
        return Response([SellerSaleSerializer(sale, context=context).data for sale in sales])


class SaleDetailView(APIView):
    @extend_schema(
        summary="One sale to send",
        description="404 `not_found` unless it is a sale of her bag.",
        operation_id="sell_sales_detail",
        tags=["Selling desk"],
        responses=SellerSaleSerializer,
    )
    def get(self, request: Request, id: str) -> Response:
        return _answer(_seller(request), id)


class SaleSentView(APIView):
    @extend_schema(
        summary="I've sent it",
        description="She has handed the bag to her courier (build E75): the order becomes "
        "`shipped`, the bag in transit, and the buyer is emailed the courier and tracking "
        "number. Errors: 404 `not_found`; 409 `nothing_to_send` (already sent, or "
        "cancelled); 422 `carrier_invalid`, 422 `tracking_number_invalid`.",
        operation_id="sell_sales_sent",
        tags=["Selling desk"],
        request=MarkSentSerializer,
        responses=SellerSaleSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        seller = _seller(request)
        order = seller_shipping.her_sale(seller, id)  # E80: whose it is before what was sent
        body = MarkSentSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        seller_shipping.mark_sent(
            order,
            by=seller,
            carrier=body.validated_data["carrier"],
            carrier_name=body.validated_data.get("carrier_name", ""),
            tracking_number=body.validated_data["tracking_number"],
        )
        return _answer(seller, id)
