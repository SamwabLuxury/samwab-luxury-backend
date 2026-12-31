import secrets

from django.conf import settings
from django.utils.cache import add_never_cache_headers
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.platform.core import jobs, status
from apps.platform.core.exceptions import NotFoundError


class HealthView(APIView):
    """Says whether the API process is up.

    Hosts and uptime checkers call this, so it needs no login
    and does not touch the database.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        summary="Check that the API is running",
        responses=inline_serializer("Health", {"status": serializers.CharField()}),
        auth=[],
    )
    def get(self, request: Request) -> Response:
        return Response({"status": "ok"})


class StatusView(APIView):
    """What the website's status page shows (build E69).

    The API answering at all means the site's server is up. The database and payments
    are checked at most once a minute (see ``core.status``).
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        summary="Whether the database and payments are working",
        description="Checked at most once a minute; `checked_at` says when. "
        "`not_set_up`: no payment key on this server.",
        responses=inline_serializer(
            "SiteStatus",
            {
                "checked_at": serializers.DateTimeField(),
                "database": serializers.ChoiceField(choices=["working", "down"]),
                "payments": serializers.ChoiceField(choices=["working", "down", "not_set_up"]),
            },
        ),
        auth=[],
    )
    def get(self, request: Request) -> Response:
        response = Response(status.current())
        add_never_cache_headers(response)
        return response


class JobsView(APIView):
    """Runs the jobs that keep the shop tidy (build E30): ``GET jobs/run/<secret>/``.

    Render's free plan has no scheduler, so UptimeRobot (free plan: a plain GET
    every 30 minutes, no custom headers) calls this address. The secret is part of
    the address and lives only in ``DJANGO_JOBS_SECRET``. A wrong secret, or none
    set, answers like any unknown address: 404 ``not_found``. Every job is safe to
    run twice, so a repeated or overlapping call does no harm.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(exclude=True)
    def get(self, request: Request, secret: str) -> Response:
        expected = settings.JOBS_SECRET
        if not expected or not secrets.compare_digest(secret.encode(), expected.encode()):
            raise NotFoundError()
        response = Response({"jobs": jobs.run_all(seconds=settings.JOBS_SECONDS)})
        add_never_cache_headers(response)
        return response
