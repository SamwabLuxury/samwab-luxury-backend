"""The photo service's results come in here: ``POST /webhooks/ml/`` (build E38)."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.intelligence.ml import client, services


class MlWebhookView(APIView):
    authentication_classes = ()  # no session, so no CSRF check
    permission_classes = (AllowAny,)

    @extend_schema(
        summary="Photo service webhook",
        description="Results of jobs sent to the photo service. Checked with "
        "`X-Samwab-Signature: sha256=<HMAC-SHA256 of the raw body>` (shared secret "
        "`DJANGO_ML_WEBHOOK_SECRET`). 200 when taken in, and again for a run already "
        "taken in (so the service stops retrying); 401 `ml_signature_invalid`; 400 "
        "`ml_result_not_understood`; 404 `ml_run_unknown`. Not called by the web app.",
        operation_id="webhook_ml",
        tags=["Webhooks"],
        auth=[],
        request={"application/json": {"type": "object"}},
        responses={200: OpenApiResponse(description="Received")},
    )
    def post(self, request: Request) -> Response:
        # The raw bytes, before anything parses them: the signature covers them exactly.
        body = request._request.body
        run = services.receive_result(body, request.headers.get(client.SIGNATURE_HEADER))
        return Response({"received": True, "run_id": str(run.pk), "status": run.status})
