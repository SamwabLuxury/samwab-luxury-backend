"""Price candidates from the ML team's weekly price job:
``POST /internal/comparable-candidates/`` (build E52; their guide, section 10).

Signed like the webhooks: ``X-Samwab-Signature: sha256=<HMAC-SHA256 of the raw
body>`` with the shared secret; 401 otherwise. Answers ``{"stored", "duplicates",
"skipped"}`` for the whole batch; 400 only when the batch is unreadable, because any
refusal stops that week's run. Not in the API description: the web app never calls it.
"""

from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.intelligence.ml import client


@extend_schema(exclude=True)
class ComparableCandidatesView(APIView):
    authentication_classes = ()  # no session, so no CSRF check
    permission_classes = (AllowAny,)

    def post(self, request: Request) -> Response:
        from apps.shop.pricing import candidates

        # The raw bytes, before anything parses them: the signature covers them exactly.
        body = request._request.body
        return Response(candidates.receive(body, request.headers.get(client.SIGNATURE_HEADER)))
