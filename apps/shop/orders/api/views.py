"""Orders: pay for the pieces in the bag, see my orders, cancel before paying. Login required."""

from typing import Any

from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.platform.core.exceptions import NotFoundError
from apps.platform.core.money import Money
from apps.platform.idempotency.api import idempotent
from apps.shop.listings.models import Listing
from apps.shop.orders import courier, selectors, services
from apps.shop.orders.api.serializers import (
    CourierBookingSerializer,
    MyPieceSerializer,
    OrderCreateSerializer,
    OrderSerializer,
    PaymentStepSerializer,
)
from apps.shop.orders.enums import OrderStatus
from apps.shop.orders.exceptions import ReservationNotAvailableError
from apps.shop.orders.models import Order, OrderItem
from apps.users.accounts.models import User


def _user(request: Request) -> User:
    return request.user  # type: ignore[return-value]


class OrderListView(ListAPIView):  # type: ignore[type-arg]
    serializer_class = OrderSerializer

    def get_serializer_context(self) -> dict[str, Any]:
        return {**super().get_serializer_context(), "user": self.request.user}

    def get_queryset(self) -> QuerySet[Order]:
        params = self.request.query_params
        role = params.get("role", "buyer")
        state = params.get("status", "")
        if role not in ("buyer", "seller") or (state and state not in OrderStatus.values):
            raise serializers.ValidationError(
                {"role" if role not in ("buyer", "seller") else "status": "Unknown value."}
            )
        return selectors.orders_of(_user(self.request), role=role, status=state)

    @extend_schema(
        summary="My orders, as buyer or seller",
        operation_id="orders_list",
        tags=["Orders"],
        parameters=[
            OpenApiParameter("role", enum=["buyer", "seller"], description="Default buyer."),
            OpenApiParameter("status", enum=OrderStatus.values),
        ],
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        summary="Pay for the pieces in the bag",
        description="One order and one payment for every piece in `listing_ids` (1 to 10, "
        "build E27): returns the order and a Stripe PaymentIntent to confirm in the browser. "
        "The pieces are held for 15 minutes (`pay_by`); the order is paid only when Stripe "
        "confirms it, and then every piece is sold together. 404 if a listing does not "
        "exist; 409 `listing_unavailable` naming the piece that is sold, withdrawn or being "
        "paid for by another buyer (nothing is held: remove it and try again); 422 "
        "`bag_not_valid` for a piece twice or more than 10; 422 "
        "`reservation_not_available` for `reserve`; 422 "
        "`delivery_choice_not_available` for a delivery choice not offered yet (for now "
        "only `buyer_courier`, with `shipping_address_id`); 502 "
        "`payment_provider_error` if Stripe cannot be reached (nothing is saved).",
        operation_id="orders_create",
        tags=["Orders"],
        request=OrderCreateSerializer,
        responses={201: PaymentStepSerializer},
    )
    @idempotent
    def post(self, request: Request) -> Response:
        user = _user(request)
        incoming = OrderCreateSerializer(data=request.data, context={"user": user})
        incoming.is_valid(raise_exception=True)
        data: dict[str, Any] = dict(incoming.validated_data)
        ids = data.pop("listing_ids")
        found = Listing.objects.in_bulk(ids)
        if len(found) != len(ids):
            raise NotFoundError("One of the pieces in your bag no longer exists. Remove it.")
        if data.pop("payment_option") == "reserve":
            raise ReservationNotAvailableError()
        order, client_secret = services.create_order(user, [found[i] for i in ids], **data)
        order = selectors.order_for(user, order.pk) or order
        payment = order.payments.get()
        step = {
            "order": order,
            "payment": {
                "id": payment.pk,
                "kind": payment.kind,
                "amount": Money(payment.amount_minor, payment.currency),
                "client_secret": client_secret,
            },
        }
        body = PaymentStepSerializer(step, context={"user": user, "request": request}).data
        return Response(body, status=status.HTTP_201_CREATED)


class OrderDetailView(APIView):
    @extend_schema(
        summary="Get an order",
        operation_id="orders_get",
        tags=["Orders"],
        responses=OrderSerializer,
    )
    def get(self, request: Request, id: str) -> Response:
        order = selectors.order_for(_user(request), id)
        if order is None:
            raise NotFoundError()
        return Response(
            OrderSerializer(order, context={"user": request.user, "request": request}).data
        )


class OrderCancelView(APIView):
    @extend_schema(
        summary="Cancel before payment",
        description="Only while waiting for payment (409 `order_not_cancellable`). If the "
        "payment went through at that moment, the order ends paid (409 `order_already_paid`).",
        operation_id="orders_cancel",
        tags=["Orders"],
        request=None,
        responses=OrderSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        user = _user(request)
        order = selectors.order_for(user, id)
        if order is None or order.buyer_id != user.pk:
            raise NotFoundError()
        services.cancel_order(order, by=user)
        fresh = selectors.order_for(user, id)
        return Response(OrderSerializer(fresh, context={"user": user, "request": request}).data)


class OrderCourierView(APIView):
    @extend_schema(
        summary="Give the courier booking for collection",
        description="The buyer's own courier, which collects her paid order at the vault "
        "(build E31). Send it again to change it, until staff hand the order over (409 "
        "`already_handed_over`). Before payment: 409 `courier_not_needed_yet`. A collection "
        "time in the past: 422 `collection_time_past`. Staff check the agent's name at the "
        "hand-over, which moves the order to `shipped`.",
        operation_id="orders_courier",
        tags=["Orders"],
        request=CourierBookingSerializer,
        responses=OrderSerializer,
    )
    def put(self, request: Request, id: str) -> Response:
        user = _user(request)
        order = selectors.order_for(user, id)
        if order is None or order.buyer_id != user.pk:
            raise NotFoundError()
        body = CourierBookingSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        courier.book(order, by=user, **body.validated_data)
        fresh = selectors.order_for(user, id)
        return Response(OrderSerializer(fresh, context={"user": user, "request": request}).data)


class MyPiecesView(ListAPIView):  # type: ignore[type-arg]
    """The pieces she bought and still has, for My Vault (build E33)."""

    serializer_class = MyPieceSerializer

    def get_queryset(self) -> QuerySet[OrderItem]:
        return selectors.my_pieces(_user(self.request))

    @extend_schema(
        summary="My pieces",
        description="The pieces she bought and still has, newest first: where each one "
        "is (`in_vault`, `with_courier`, `delivered`) and her next step "
        "(`book_courier` while she has not booked her courier). A refunded piece is "
        "not listed. Login required; anyone else's pieces are never shown.",
        operation_id="me_pieces_list",
        tags=["Orders"],
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)
