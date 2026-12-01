from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.accounts import email_codes, services
from apps.users.accounts.api.serializers import (
    CodeSentSerializer,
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
