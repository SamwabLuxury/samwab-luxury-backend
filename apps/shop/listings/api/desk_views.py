"""The selling desk (build E65): her own listings and the counts over them."""

from django.conf import settings
from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.pieces.api.serializers import PublicPieceSerializer, vault_location
from apps.inventory.pieces.models import Piece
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


class VaultPieceSerializer(serializers.Serializer[Piece]):
    """A piece of hers kept in the vault and not for sale (build E76)."""

    piece = PublicPieceSerializer(source="*")
    where = serializers.SerializerMethodField(help_text='Such as "Vault 1 · shelf 14-B".')

    def get_where(self, piece: Piece) -> str:
        return vault_location(piece) or str(settings.VAULT_NAME)


@extend_schema_view(
    get=extend_schema(
        summary="My pieces in the vault, not for sale",
        description="Pieces she owns that sit in the vault and aren't listed, newest change "
        "first (build E76): the desk's “In Vault 1 · not listed” rows. A piece she has just "
        "bought that waits for her courier isn't here (My Vault shows it).",
        operation_id="desk_vault_pieces",
        tags=TAG,
    )
)
class MyVaultPiecesView(ListAPIView):  # type: ignore[type-arg]
    serializer_class = VaultPieceSerializer
    pagination_class = ordered_by("-updated_at", "-id")

    def get_queryset(self) -> QuerySet[Piece]:
        user: User = self.request.user  # type: ignore[assignment]
        return selectors.my_vault_pieces(user)


class DeskSummaryView(APIView):
    @extend_schema(
        summary="My selling desk in numbers",
        description="How many of her listings are on sale and sold, how many buyers' "
        "offers wait for her answer (the desk menu's “Offers (n)”), and how many of her "
        "pieces are kept in the vault and not for sale (`in_vault`, build E76).",
        operation_id="desk_summary",
        tags=TAG,
        responses=DeskSummarySerializer,
    )
    def get(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        return Response(DeskSummarySerializer(selectors.desk_summary(user)).data)
