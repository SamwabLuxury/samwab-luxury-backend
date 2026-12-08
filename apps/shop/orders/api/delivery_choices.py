"""``GET /api/v1/delivery-choices/``: what checkout offers now (build E37). No login."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.platform.core.api.caching import CATALOG, PublicCache
from apps.shop.orders import delivery_choices
from apps.shop.orders.enums import DeliveryChoice


class DeliveryChoiceSerializer(serializers.Serializer[None]):
    code = serializers.ChoiceField(
        choices=DeliveryChoice.choices, help_text="Send it as `delivery_choice` at checkout."
    )
    name = serializers.CharField(help_text="The choice's name, such as “Collect in person”.")
    detail = serializers.CharField(help_text="One sentence under the name.")
    needs_address = serializers.BooleanField(
        help_text="True: checkout also needs `shipping_address_id` (one of her addresses)."
    )


class VaultCitySerializer(serializers.Serializer[None]):
    city = serializers.CharField()
    region = serializers.CharField(help_text="The state, such as IL.")


class DeliveryChoicesSerializer(serializers.Serializer[delivery_choices.Offered]):
    choices = DeliveryChoiceSerializer(
        many=True, help_text="Every choice checkout accepts now, in the order to show them."
    )
    collect_in_person_at = VaultCitySerializer(
        allow_null=True,
        help_text="Where she collects, when “Collect in person” is offered; null when "
        "it is not. The street address comes with her order, once paid.",
    )


class DeliveryChoicesView(PublicCache, APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    cache_seconds = CATALOG

    @extend_schema(
        summary="Delivery choices offered now",
        description="The delivery choices checkout accepts now, with the words to show. "
        "Checkout answers 422 `delivery_choice_not_available` for any other, so show only "
        "these. No login needed; caches may keep the answer for 5 minutes.",
        operation_id="delivery_choices_list",
        tags=["Orders"],
        auth=[],
        responses=DeliveryChoicesSerializer,
    )
    def get(self, request: Request) -> Response:
        return Response(DeliveryChoicesSerializer(delivery_choices.offered()).data)
