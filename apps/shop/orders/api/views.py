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
from apps.shop.orders import (
    courier,
    delivery,
    new_address_check,
    returns,
    selectors,
    services,
)
from apps.shop.orders.api.serializers import (
    CollectionBookingSerializer,
    CourierBookingSerializer,
    MyPieceSerializer,
    OrderCreateSerializer,
    OrderSerializer,
    PaymentStepSerializer,
    ReturnAskSerializer,
)
from apps.shop.orders.enums import OrderStatus
from apps.shop.orders.exceptions import ReservationNotAvailableError
from apps.shop.orders.models import Order, OrderItem
from apps.users.accounts.models import User


def _user(request: Request) -> User:
    return request.user  # type: ignore[return-value]


class OrderListView(ListAPIView):  # type: ignore[type-arg]
    change_throttle_scope = "checkout"  # build E80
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
        "The pieces are held for `CHECKOUT_HOLD_MINUTES` (10 minutes, `pay_by`); "
        "the order is paid only when Stripe "
        "confirms it, and then every piece is sold together. 404 if a listing does not "
        "exist; 409 `listing_unavailable` naming the piece that is sold, withdrawn or being "
        "paid for by another buyer (nothing is held: remove it and try again); 422 "
        "`bag_not_valid` for a piece twice or more than 10; 422 "
        "`reservation_not_available` for `reserve`; 422 "
        "`delivery_choice_not_available` for a delivery choice not offered yet (for now "
        "only `buyer_courier`, with `shipping_address_id`); 502 "
        "`payment_provider_error` if Stripe cannot be reached (nothing is saved); 403 "
        "`reauthentication_required` (E60) for courier delivery to an address she has never "
        "had an order delivered to, unless she gave her password or two-step code in the "
        "last 10 minutes (`errors[].field`: `password`, `mfa`). Prove it with allauth, then "
        "send again with a new Idempotency-Key.",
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
        # E60: a never-used address needs her password or two-step code, recently.
        new_address_check.check(request._request, user, data.get("shipping_address"))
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


class OrderCollectionView(APIView):
    @extend_schema(
        summary="Book collecting in person",
        description="When she will come to the vault and who will collect (build E34), for "
        "an order with `delivery_choice` `collect_in_person` that is paid. Send it again to "
        "change it until the hand-over. Errors: 409 `not_collecting_in_person`, 409 "
        "`already_delivered`, 422 `collection_time_past`, 422 `collector_name_required`. "
        "Staff check the collector's photo ID against the name at the hand-over; the order is "
        "then `delivered` and the 12 hours to ask for a return start.",
        operation_id="orders_collection",
        tags=["Orders"],
        request=CollectionBookingSerializer,
        responses=OrderSerializer,
    )
    def put(self, request: Request, id: str) -> Response:
        user = _user(request)
        order = _her_order(user, id)
        body = CollectionBookingSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        delivery.book_collection(order, by=user, **body.validated_data)
        return _answer(user, id, request)


class OrderConfirmDeliveryView(APIView):
    @extend_schema(
        summary="She says it arrived",
        description="Her courier delivered the order (build E34): the order becomes "
        "`delivered` and she has 12 hours (`return_window_ends_at`) to ask for a return; "
        "after that the sale is final (`completed`). If she never presses it, staff record "
        "the delivery from the courier's tracking. Errors: 409 `not_on_its_way` (not handed "
        "to her courier yet), 409 `already_delivered`.",
        operation_id="orders_confirm_delivery",
        tags=["Orders"],
        request=None,
        responses=OrderSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        user = _user(request)
        delivery.confirm_delivery(_her_order(user, id), by=user)
        return _answer(user, id, request)


class OrderReturnView(APIView):
    @extend_schema(
        summary="Ask to return the order",
        description='Within 12 hours of delivery (build E34, Figma "10 \u00b7 Returns"). '
        "`changed_mind`: `not_worn`, `tag_attached` and `all_included` must all be true; "
        "the return starts at once and she sends it back with her courier (the address "
        "and the reference come in `return_request.send_to` and by email). "
        "`not_as_described`: `note` says what is different; a person decides, and she is "
        "emailed. Errors: 409 `not_delivered_yet`, 409 `return_window_closed`, 409 "
        "`return_already_requested`, 422 `return_checks_required`, 422 "
        "`return_note_required`. 201 with the order.",
        operation_id="orders_return",
        tags=["Orders"],
        request=ReturnAskSerializer,
        responses={201: OrderSerializer},
    )
    def post(self, request: Request, id: str) -> Response:
        user = _user(request)
        order = _her_order(user, id)
        body = ReturnAskSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        returns.ask(
            order,
            by=user,
            reason=data["reason"],
            note=data["note"],
            answers={name: data[name] for name in returns.CHECKS},
        )
        return _answer(user, id, request, status_code=201)


def _her_order(user: User, id: str) -> Order:
    order = selectors.order_for(user, id)
    if order is None or order.buyer_id != user.pk:
        raise NotFoundError()
    return order


def _answer(user: User, id: str, request: Request, status_code: int = 200) -> Response:
    fresh = selectors.order_for(user, id)
    data = OrderSerializer(fresh, context={"user": user, "request": request}).data
    return Response(data, status=status_code)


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
