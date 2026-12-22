"""The selling desk (build E65): her own listings and the counts over them."""

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.platform.core.api.pagination import ordered_by
from apps.shop.listings import selectors
from apps.shop.listings.api.serializers import DeskSummarySerializer, MyListingSerializer
from apps.shop.listings.models import Listing
from apps.users.accounts.models import User

TAG = ["Selling desk"]


@extend_schema_view(
    get=extend_schema(
        summary="My listings",
        description="Her listings for her selling desk, newest change first: on sale, sold, "
        "taken down or ended (never staff drafts). Each as buyers see it, plus her lowest "
        "price, whether buyers may make offers, buyers' offers waiting for her answer and "
        "the highest of them, its drop and her bag in the sell flow.",
        operation_id="desk_listings",
        tags=TAG,
    )
)
class MyListingsView(ListAPIView):  # type: ignore[type-arg]
    serializer_class = MyListingSerializer
    pagination_class = ordered_by("-updated_at", "-id")

    def get_queryset(self) -> QuerySet[Listing]:
        user: User = self.request.user  # type: ignore[assignment]
        return selectors.my_listings(user)


class DeskSummaryView(APIView):
    @extend_schema(
        summary="My selling desk in numbers",
        description="How many of her listings are on sale and sold, and how many buyers' "
        "offers wait for her answer (the desk menu's “Offers (n)”).",
        operation_id="desk_summary",
        tags=TAG,
        responses=DeskSummarySerializer,
    )
    def get(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        return Response(DeskSummarySerializer(selectors.desk_summary(user)).data)
