"""S13 "Finish payout setup" (build E58): ``/api/v1/sell/payouts/``.

Signed in. Her own setup only. Bank details never pass through Samwab: she types them
on Stripe's form (``account-link``); the card is confirmed in the browser with Stripe
(``card``), then ``card/done`` keeps it once Stripe agrees.
"""

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.money.payments import payout_setup
from apps.users.accounts.models import User

TAG = ["Selling"]


class PayoutAccountSerializer(serializers.Serializer):  # type: ignore[type-arg]
    state = serializers.ChoiceField(
        choices=["not_set_up", "checking", "action_needed", "set_up"],
        help_text="`not_set_up` until she finishes Stripe's form; `checking` while Stripe "
        "checks it; `action_needed` when Stripe asks her for more (send her back with a new "
        "link); `set_up` once Stripe can pay her.",
    )
    started = serializers.BooleanField(help_text="She has opened Stripe's form before.")
    bank_name = serializers.CharField(allow_blank=True)
    bank_last4 = serializers.CharField(allow_blank=True, help_text="“Bank account ···· 0912”.")
    currency = serializers.CharField(allow_blank=True, help_text="“USD” once set up.")


class CardOnFileSerializer(serializers.Serializer):  # type: ignore[type-arg]
    state = serializers.ChoiceField(choices=["not_set_up", "saved"])
    brand = serializers.CharField(allow_blank=True, help_text="“Visa”.")
    last4 = serializers.CharField(allow_blank=True)


class PayoutSetupSerializer(serializers.Serializer):  # type: ignore[type-arg]
    payout_account = PayoutAccountSerializer()
    card = CardOnFileSerializer()
    ready_to_list = serializers.BooleanField(help_text="Both rows are done.")
    required_to_list = serializers.BooleanField(
        help_text="Listing is refused until `ready_to_list` (409 `payouts_not_set_up`)."
    )


class AccountLinkRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    return_to = serializers.CharField(
        max_length=300,
        help_text="The path on samwabluxury.com she comes back to, such as "
        "`/sell/bags/<id>/payouts`. Stripe adds nothing; we add `payouts=back`, or "
        "`payouts=again` when the link expired (ask for a new one).",
    )

    def validate_return_to(self, value: str) -> str:
        if not value.startswith("/") or value.startswith("//") or "\\" in value:
            raise serializers.ValidationError("A path on our site, starting with one slash.")
        return value


class AccountLinkSerializer(serializers.Serializer):  # type: ignore[type-arg]
    url = serializers.URLField(help_text="Stripe's form. Open it at once: it works once.")


class CardStartSerializer(serializers.Serializer):  # type: ignore[type-arg]
    client_secret = serializers.CharField(
        help_text="Confirm it with Stripe.js `confirmSetup` (Payment Element, cards only)."
    )


class CardDoneRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    setup_intent_id = serializers.CharField(max_length=255, help_text="The `seti_…` she confirmed.")


def _body(state: payout_setup.PayoutState) -> dict[str, object]:
    return {
        "payout_account": {
            "state": state.account_state,
            "started": state.account_started,
            "bank_name": state.bank_name,
            "bank_last4": state.bank_last4,
            "currency": state.currency,
        },
        "card": {"state": state.card_state, "brand": state.card_brand, "last4": state.card_last4},
        "ready_to_list": state.ready_to_list,
        "required_to_list": settings.SELL_PAYOUTS_REQUIRED,
    }


def _user(request: Request) -> User:
    return request.user  # type: ignore[return-value]


class PayoutSetupView(APIView):
    @extend_schema(
        summary="My payout setup",
        description="S13's two rows: the payout account (Stripe) and the card for the "
        "failed-sale fee. Anything unfinished is read again from Stripe first.",
        operation_id="sell_payouts",
        tags=TAG,
        responses=PayoutSetupSerializer,
    )
    def get(self, request: Request) -> Response:
        return Response(PayoutSetupSerializer(_body(payout_setup.current(_user(request)))).data)


class PayoutAccountLinkView(APIView):
    @extend_schema(
        summary="Open Stripe's form for my bank details",
        description="A one-time link to Stripe's form (US, paid in USD). The first call "
        "makes her payout account. 502 `payment_provider_error` if Stripe can't be reached.",
        operation_id="sell_payouts_account_link",
        tags=TAG,
        request=AccountLinkRequestSerializer,
        responses=AccountLinkSerializer,
    )
    def post(self, request: Request) -> Response:
        body = AccountLinkRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        url = payout_setup.payout_account_link(
            _user(request), return_to=body.validated_data["return_to"]
        )
        return Response(AccountLinkSerializer({"url": url}).data)


class CardStartView(APIView):
    @extend_schema(
        summary="Start saving my card",
        description="For the failed-sale fee only. Returns the client secret the browser "
        "confirms the card with (Stripe Elements). Each call starts afresh.",
        operation_id="sell_payouts_card",
        tags=TAG,
        request=None,
        responses=CardStartSerializer,
    )
    def post(self, request: Request) -> Response:
        secret = payout_setup.start_card(_user(request))
        return Response(CardStartSerializer({"client_secret": secret}).data)


class CardDoneView(APIView):
    @extend_schema(
        summary="I confirmed my card",
        description="After Stripe.js confirmed it: keeps the card once Stripe says it is "
        "saved, and answers like `GET /sell/payouts/`. 404 when the id isn't her latest card "
        "setup.",
        operation_id="sell_payouts_card_done",
        tags=TAG,
        request=CardDoneRequestSerializer,
        responses=PayoutSetupSerializer,
    )
    def post(self, request: Request) -> Response:
        body = CardDoneRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        payout_setup.card_confirmed(_user(request), body.validated_data["setup_intent_id"])
        return Response(PayoutSetupSerializer(_body(payout_setup.current(_user(request)))).data)
