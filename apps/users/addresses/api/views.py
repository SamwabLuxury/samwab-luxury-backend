"""A buyer's own delivery addresses. Login is required (the project default)."""

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import ListCreateAPIView, RetrieveUpdateDestroyAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.users.accounts.models import User
from apps.users.addresses import selectors, services
from apps.users.addresses.api.serializers import AddressSerializer
from apps.users.addresses.models import Address


@extend_schema_view(
    get=extend_schema(
        summary="List my addresses", operation_id="addresses_list", tags=["Accounts"]
    ),
    post=extend_schema(
        summary="Add an address",
        description="The first address becomes the default; sending `is_default: true` "
        "makes the new one the default instead of the old. At most 20 per account "
        "(422 `address_limit_reached`).",
        operation_id="addresses_create",
        tags=["Accounts"],
    ),
)
class AddressListView(ListCreateAPIView):  # type: ignore[type-arg]
    change_throttle_scope = "addresses"  # build E80
    serializer_class = AddressSerializer

    def get_queryset(self) -> QuerySet[Address]:
        user: User = self.request.user  # type: ignore[assignment]
        return selectors.addresses_of(user)

    def create(self, request: Request, *args: object, **kwargs: object) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user: User = request.user  # type: ignore[assignment]
        address = services.add_address(user, **serializer.validated_data)
        return Response(AddressSerializer(address).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(
        summary="One of my addresses", operation_id="addresses_retrieve", tags=["Accounts"]
    ),
    patch=extend_schema(
        summary="Change an address",
        description="Send only what changes (build E33). `is_default: true` makes it the "
        "default instead of the old one; `is_default: false` on the default is refused "
        "(422 `default_address_needed`): choose another address as the default instead. "
        "Orders keep their own copy of the address, so past orders never change.",
        operation_id="addresses_update",
        tags=["Accounts"],
    ),
    delete=extend_schema(
        summary="Remove an address",
        description="204 with no body (build E33). If it was the default, her newest other "
        "address becomes the default. Past orders keep their own copy.",
        operation_id="addresses_destroy",
        tags=["Accounts"],
    ),
)
class AddressDetailView(RetrieveUpdateDestroyAPIView):  # type: ignore[type-arg]
    change_throttle_scope = "addresses"  # build E80
    """One of her own addresses: anyone else's answers 404."""

    serializer_class = AddressSerializer
    http_method_names = ("get", "patch", "delete", "head", "options")  # no PUT

    def get_queryset(self) -> QuerySet[Address]:
        user: User = self.request.user  # type: ignore[assignment]
        return selectors.addresses_of(user)

    def update(self, request: Request, *args: object, **kwargs: object) -> Response:
        address = self.get_object()
        serializer = self.get_serializer(address, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        changed = services.update_address(address, **serializer.validated_data)
        return Response(AddressSerializer(changed).data)

    def destroy(self, request: Request, *args: object, **kwargs: object) -> Response:
        services.delete_address(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)
