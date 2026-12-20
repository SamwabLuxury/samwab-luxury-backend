"""S1.3 "Confirm it's you" (build E59): ``/api/v1/sell/identity/``.

Signed in; her own check only. She photographs her ID and takes a selfie on Stripe's own
page (``start``); Samwab keeps only the outcome.
"""

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.money.payments import identity_check
from apps.money.payments.api.payouts import AccountLinkSerializer, _user

TAG = ["Selling"]


class IdentitySerializer(serializers.Serializer):  # type: ignore[type-arg]
    state = serializers.ChoiceField(
        choices=["not_started", "processing", "verified", "try_again"],
        help_text="`not_started` (or not finished on Stripe's page); `processing` while Stripe "
        "checks; `verified`; `try_again` when Stripe refused (`problem` says what to do).",
    )
    problem = serializers.CharField(allow_blank=True, help_text="Only with `try_again`.")
    required_to_list = serializers.BooleanField(
        help_text="Listing is refused until `verified` (409 `identity_not_verified`)."
    )


class IdentityStartSerializer(serializers.Serializer):  # type: ignore[type-arg]
    return_to = serializers.CharField(
        max_length=300,
        help_text="The path on samwabluxury.com she comes back to (we add `identity=back`).",
    )

    def validate_return_to(self, value: str) -> str:
        if not value.startswith("/") or value.startswith("//") or "\\" in value:
            raise serializers.ValidationError("A path on our site, starting with one slash.")
        return value


def _body(state: identity_check.IdentityState) -> dict[str, object]:
    return {
        "state": state.state,
        "problem": state.problem,
        "required_to_list": settings.SELL_IDENTITY_REQUIRED,
    }


class IdentityView(APIView):
    @extend_schema(
        summary="My ID check",
        description="Read again from Stripe while it isn't finished.",
        operation_id="sell_identity",
        tags=TAG,
        responses=IdentitySerializer,
    )
    def get(self, request: Request) -> Response:
        return Response(IdentitySerializer(_body(identity_check.current(_user(request)))).data)


class IdentityStartView(APIView):
    @extend_schema(
        summary="Open Stripe's page to confirm it's me",
        description="A photo ID (driver's license, passport or ID card) and a live selfie. "
        "The link works once. 409 `identity_already_verified`; 502 `payment_provider_error`.",
        operation_id="sell_identity_start",
        tags=TAG,
        request=IdentityStartSerializer,
        responses=AccountLinkSerializer,
    )
    def post(self, request: Request) -> Response:
        body = IdentityStartSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        url = identity_check.start(_user(request), return_to=body.validated_data["return_to"])
        return Response(AccountLinkSerializer({"url": url}).data)
