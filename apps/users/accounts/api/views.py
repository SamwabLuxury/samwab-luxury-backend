from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.accounts import activity, email_change, email_codes, services, sign_in_alert
from apps.users.accounts.api.serializers import (
    ActivitySerializer,
    CodeSentSerializer,
    EmailChangeSerializer,
    EmailCodeSerializer,
    MeSerializer,
)
from apps.users.accounts.models import User


class MeView(APIView):
    """The logged-in user's own account. Login is required (the project default)."""

    @extend_schema(
        summary="Current user",
        description="Her profile, roles and the onboarding steps still waiting. "
        "The web app uses `roles` and `next_steps` to choose which screen to open.",
        responses=MeSerializer,
    )
    def get(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        return Response(MeSerializer(user).data)

    @extend_schema(summary="Update profile", request=MeSerializer, responses=MeSerializer)
    def patch(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        serializer = MeSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_profile(user=user, changes=dict(serializer.validated_data))
        return Response(MeSerializer(user).data)


class SendEmailCodeView(APIView):
    """Email her a new 6-digit code (build E26: "Send a new code", "Verify now")."""

    @extend_schema(
        summary="Send a new email code",
        description="Ends any older code. At most one a minute (429 `code_too_soon`, the "
        "wait in seconds in `detail`) and 5 an hour (429 `too_many_codes`). 409 "
        "`email_already_verified` when there is nothing to verify.",
        request=None,
        responses={202: CodeSentSerializer},
    )
    def post(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        email_codes.send(user, request._request)
        body = {"sent_to": user.email, "resend_after_seconds": email_codes.RESEND_AFTER_SECONDS}
        return Response(CodeSentSerializer(body).data, status=status.HTTP_202_ACCEPTED)


class VerifyEmailCodeView(APIView):
    """Check the code she typed; on success her email is verified (build E26)."""

    @extend_schema(
        summary="Verify her email with the code",
        description="422 `incorrect_code` (a try used; 3 per code), 422 `code_expired` "
        "(15 minutes passed, 3 tries used, a newer code sent, or none sent). Already "
        "verified: 200 again.",
        request=EmailCodeSerializer,
        responses=MeSerializer,
    )
    def post(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        serializer = EmailCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email_codes.verify(user, serializer.validated_data["code"])
        return Response(MeSerializer(user).data)


class EmailChangeView(APIView):
    """Start changing her sign-in email: a code goes to the new address (build E35)."""

    @extend_schema(
        summary="Change email: send a code to the new address",
        description="Nothing changes until she confirms with the code. 422 `same_email`; "
        "409 `email_taken` (another account uses it); 429 `code_too_soon` / "
        "`too_many_codes` (the same limits as the verification code).",
        request=EmailChangeSerializer,
        responses={202: CodeSentSerializer},
    )
    def post(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        serializer = EmailChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email_change.start(user, serializer.validated_data["email"], request._request)
        body = {
            "sent_to": serializer.validated_data["email"].lower(),
            "resend_after_seconds": email_codes.RESEND_AFTER_SECONDS,
        }
        return Response(CodeSentSerializer(body).data, status=status.HTTP_202_ACCEPTED)


class EmailChangeConfirmView(APIView):
    """Finish changing her email with the code from the new address (build E35)."""

    @extend_schema(
        summary="Change email: confirm with the code",
        description="On success the new address is her sign-in email (verified), and the "
        "old address gets a notice. 422 `incorrect_code` (3 tries per code), 422 "
        "`code_expired`, 409 `email_taken` (taken meanwhile).",
        request=EmailCodeSerializer,
        responses=MeSerializer,
    )
    def post(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        serializer = EmailCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email_change.confirm(user, serializer.validated_data["code"], request._request)
        return Response(MeSerializer(user).data)


class ActivityView(APIView):
    """Her account's recent activity, newest first (build E35, Figma 07)."""

    @extend_schema(
        summary="Recent account activity",
        description="The last 20 sign-ins, password and two-step changes and email changes, "
        "with the device (user agent). Signed-in devices themselves come from allauth: "
        "`GET /_allauth/browser/v1/auth/sessions`.",
        responses=ActivitySerializer(many=True),
    )
    def get(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        events = activity.recent_for(user)
        return Response(ActivitySerializer(events, many=True).data)  # type: ignore[arg-type]


class NewSignInSerializer(serializers.Serializer):  # type: ignore[type-arg]
    device = serializers.CharField(
        allow_null=True, help_text="“Safari on iPhone”; null when there is nothing to ask."
    )
    at = serializers.DateTimeField(allow_null=True)


class NewSignInView(APIView):
    """“Was this you?” on her security page (build E61, Figma 07)."""

    @extend_schema(
        summary="A new-device sign-in to ask her about",
        description="Her latest sign-in from a device new to her account (the one the "
        "sign-in alert email was about) in the last 7 days, unless she has said it was her "
        "since. `device` and `at` are null when there is nothing to ask. If it wasn't her: "
        "sign out other devices (allauth `DELETE /_allauth/browser/v1/auth/sessions`) and "
        "change the password.",
        responses=NewSignInSerializer,
    )
    def get(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        found = sign_in_alert.pending(user) or {"device": None, "at": None}
        return Response(NewSignInSerializer(found).data)


class NewSignInConfirmView(APIView):
    """She says the new sign-in was her: the question goes away (build E61)."""

    @extend_schema(
        summary="Yes, the new sign-in was me",
        description="Recorded in her activity; asked again only for a later new device.",
        request=None,
        responses={204: None},
    )
    def post(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        sign_in_alert.confirm(user, request._request)
        return Response(status=204)
