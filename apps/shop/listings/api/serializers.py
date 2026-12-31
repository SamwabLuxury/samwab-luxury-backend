from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inventory.catalog.enums import SaleSource
from apps.inventory.pieces.api.serializers import PublicPieceSerializer
from apps.inventory.pieces.enums import (
    AuthenticationBasis,
    ConditionGrade,
    Source,
    VerificationStatus,
)
from apps.platform.core.api.money import MoneySerializer
from apps.platform.core.money import Money
from apps.shop.listings.enums import AdjustmentDirection, Fulfilment, ListingStatus
from apps.shop.listings.models import Drop, Listing, ListingPriceAdjustment
from apps.shop.listings.price_explainer import price_explainer


class ListingSerializer(serializers.ModelSerializer[Listing]):
    """A listing as buyers see it. The seller's floor price is never shown."""

    piece = PublicPieceSerializer()
    ask = MoneySerializer()
    reservable = serializers.SerializerMethodField(
        help_text="True when a buyer may reserve it with a deposit. Always false until "
        "reservations are built."
    )
    reserved_until = serializers.SerializerMethodField(
        help_text="Set while a buyer's checkout holds the piece (`CHECKOUT_HOLD_MINUTES`, 10): "
        "when it goes back on sale if they don't pay. Never who."
    )
    verification_label = serializers.SerializerMethodField()

    class Meta:
        model = Listing
        fields: tuple[str, ...] = (
            "id",
            "piece",
            "fulfilment",
            "ask",
            "status",
            "reservable",
            "reserved_until",
            "verification_label",
            "is_featured",
            "published_at",
            "expires_at",
        )

    def get_reservable(self, listing: Listing) -> bool:
        return False

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_reserved_until(self, listing: Listing) -> Any:
        held = getattr(listing, "held_until", None)
        return serializers.DateTimeField().to_representation(held) if held else None

    @extend_schema_field(
        serializers.ChoiceField(
            choices=[
                "verified",
                "verification_pending",
                "buyer_authenticates",
                "authenticated_before_it_ships",
                "authenticated_by_legitapp",
            ]
        )
    )
    def get_verification_label(self, listing: Listing) -> str:
        """``verified``, ``buyer_authenticates`` (jewellery the buyer checks),
        ``authenticated_before_it_ships`` (a seller's bag that passed our photo review and
        is authenticated by LegitApp after a buyer pays, before it ships; E43, renamed in
        E53 from ``checked_by_samwab``: we never say a bag is genuine ourselves) or
        ``verification_pending``; ``authenticated_by_legitapp``: a seller's bag LegitApp
        authenticated before it was listed (build E55, S15.2)."""
        piece = listing.piece
        seller_bag = piece.source == Source.CONSIGNED and listing.fulfilment == Fulfilment.FROM_HOME
        if piece.verification_status == VerificationStatus.VERIFIED:
            # Build E55: a seller's bag LegitApp authenticated before it was listed.
            return "authenticated_by_legitapp" if seller_bag else "verified"
        if piece.authentication_basis == AuthenticationBasis.BUYER_AUTHENTICATED:
            return "buyer_authenticates"
        if piece.source == Source.CONSIGNED and listing.fulfilment == Fulfilment.FROM_HOME:
            return "authenticated_before_it_ships"
        return "verification_pending"


class SaleSerializer(serializers.Serializer[Any]):
    sold_on = serializers.DateField()
    price = MoneySerializer()
    source = serializers.ChoiceField(  # type: ignore[assignment]  # a field named like Field.source
        choices=SaleSource.choices, help_text="Where it sold: samwab, auction or marketplace."
    )


class RecentSalesSerializer(serializers.Serializer[Any]):
    grade = serializers.ChoiceField(choices=ConditionGrade.choices, help_text="The piece's grade.")
    days = serializers.IntegerField(help_text="How far back the sales go, such as 365.")
    count = serializers.IntegerField(help_text="How many sales are listed below.")
    low = MoneySerializer()
    high = MoneySerializer()
    median = MoneySerializer()
    sales = SaleSerializer(many=True, help_text="Newest first.")


class PriceAdjustmentSerializer(serializers.ModelSerializer[ListingPriceAdjustment]):
    direction = serializers.ChoiceField(choices=AdjustmentDirection.choices)
    amount = MoneySerializer(help_text="Always positive; `direction` says add or subtract.")

    class Meta:
        model = ListingPriceAdjustment
        fields = ("label", "direction", "amount")


class PriceExplainerSerializer(serializers.Serializer[Any]):
    recent_sales = RecentSalesSerializer(
        allow_null=True,
        help_text="Recent sales of the same design at the same grade. Null when the piece "
        "has no grade or nothing matched: hide the section.",
    )
    adjustments = PriceAdjustmentSerializer(many=True, help_text="Staff lines, in order.")


def _offers_on_listing() -> Any:
    from apps.shop.offers.api.serializers import OffersOnListingSerializer

    return OffersOnListingSerializer()


class ListingDropSerializer(serializers.Serializer[None]):
    """The drop a listing is a lot of, for the piece page (build E69)."""

    number = serializers.IntegerField(help_text="Drop Nº 3 is 3.")
    name = serializers.CharField()
    opens_at = serializers.DateTimeField(
        help_text='When it opens to everyone (build E70): "presented live" on the piece page.'
    )
    lot_number = serializers.IntegerField()
    lot_count = serializers.IntegerField(help_text="Its lots for sale or sold.")
    previous_lot = serializers.UUIDField(
        allow_null=True, help_text="The listing before it, round the drop; null if alone."
    )
    next_lot = serializers.UUIDField(
        allow_null=True, help_text="The listing after it, round the drop; null if alone."
    )


class MaterialNoticeSerializer(serializers.Serializer[None]):
    """What a listing's materials mean for buying it (build E69)."""

    materials = serializers.ListField(
        child=serializers.CharField(), help_text="The materials that carry a rule."
    )
    exotic = serializers.BooleanField(help_text="An exotic skin, such as crocodile.")
    cites_listed = serializers.BooleanField(help_text="On the CITES list: it can't be sent abroad.")
    domestic_only = serializers.BooleanField(help_text="Sold only within the United States.")
    notes = serializers.ListField(
        child=serializers.CharField(), help_text="Staff notes on the materials, if any."
    )


class ListingDetailSerializer(ListingSerializer):
    """One listing, for its own page: a listing card plus the price explainer (a sold piece
    keeps its page with `sold_at` and no price explainer, E19)."""

    price_explainer = serializers.SerializerMethodField()

    sold_at = serializers.DateTimeField(
        read_only=True,
        allow_null=True,
        help_text="When the piece sold; null while it is for sale. A sold piece keeps its "
        "page (status `sold`) but is not offered anywhere else.",
    )

    offers = serializers.SerializerMethodField()
    material_notice = serializers.SerializerMethodField()
    drop = serializers.SerializerMethodField()

    class Meta(ListingSerializer.Meta):
        fields = (
            *ListingSerializer.Meta.fields,
            "sold_at",
            "price_explainer",
            "offers",
            "material_notice",
            "drop",
        )

    @extend_schema_field(ListingDropSerializer(allow_null=True))
    def get_drop(self, listing: Listing) -> Any:
        """Build E69: its drop and lot, and the lots either side for the page's arrows
        (round the drop: lot 1's previous is the last). Whoever may see one lot of a drop
        may see them all, so this tells nothing new. Null outside a drop."""
        from apps.shop.listings.models import DropLot

        try:
            lot = listing.drop_lot
        except DropLot.DoesNotExist:
            return None
        drop = lot.drop
        shown = list(
            DropLot.objects.filter(
                drop=drop,
                listing__status__in=(
                    ListingStatus.LIVE,
                    ListingStatus.MATCHED,
                    ListingStatus.SOLD,
                ),
            )
            .order_by("lot_number", "id")
            .values_list("listing_id", flat=True)
        )
        place = shown.index(listing.pk) if listing.pk in shown else None
        around = place is not None and len(shown) > 1
        return {
            "number": drop.number,
            "name": drop.name,
            "opens_at": drop.public_at,
            "lot_number": lot.lot_number,
            "lot_count": len(shown),
            "previous_lot": shown[place - 1] if around and place is not None else None,
            "next_lot": shown[(place + 1) % len(shown)] if around and place is not None else None,
        }

    @extend_schema_field(MaterialNoticeSerializer(allow_null=True))
    def get_material_notice(self, listing: Listing) -> Any:
        """Build E69: the rules its materials carry (an exotic skin, CITES), for the piece
        page's notice bar; null when none does. One query, on the detail page only."""
        ruled = [
            material
            for material in listing.piece.materials.order_by("name")
            if material.is_exotic or material.cites_listed or material.domestic_only
        ]
        if not ruled:
            return None
        return {
            "materials": [material.name for material in ruled],
            "exotic": any(material.is_exotic for material in ruled),
            "cites_listed": any(material.cites_listed for material in ruled),
            "domestic_only": any(material.domestic_only for material in ruled),
            "notes": [m.restriction_note.strip() for m in ruled if m.restriction_note.strip()],
        }

    @extend_schema_field(_offers_on_listing())
    def get_offers(self, listing: Listing) -> Any:
        """Whether she can make an offer (a seller's bag, live), the smallest offer
        (half the asking price) and whether an accepted offer holds it (E44). Never
        the seller's lowest price."""
        from apps.shop.offers import services as offers

        takes = offers.takes_offers(listing)
        return {
            "accepted": takes,
            "minimum": MoneySerializer(
                Money(offers.minimum_offer_minor(listing), listing.currency)
            ).data
            if takes
            else None,
            "reserved": offers.is_reserved(listing) if takes else False,
        }

    @extend_schema_field(PriceExplainerSerializer(allow_null=True))
    def get_price_explainer(self, listing: Listing) -> Any:
        if listing.status == ListingStatus.SOLD:
            return None  # it helps a buyer decide; a sold piece is not for sale
        return PriceExplainerSerializer(price_explainer(listing)).data


class ListingFilterSerializer(serializers.Serializer[None]):
    """The query parameters of ``GET /api/v1/listings/``. Empty means no filter."""

    q = serializers.CharField(
        required=False, allow_blank=True, max_length=100, help_text="Words to search for."
    )
    brand = serializers.SlugField(
        required=False, allow_blank=True, max_length=120, help_text="A brand's slug."
    )
    category = serializers.SlugField(
        required=False,
        allow_blank=True,
        max_length=80,
        help_text="A category's slug; includes the categories under it.",
    )
    condition_min = serializers.ChoiceField(
        choices=ConditionGrade.choices,
        required=False,
        help_text="The lowest condition to show.",
    )
    price_max = serializers.IntegerField(
        required=False, min_value=0, help_text="The highest asking price, in cents."
    )
    featured = serializers.BooleanField(
        required=False, default=False, help_text="Only the featured pieces."
    )
    new_this_week = serializers.BooleanField(
        required=False,
        default=False,
        help_text='Only pieces put on sale in the last 7 days ("Back in the vault this week").',
    )

    def chosen(self) -> dict[str, Any]:
        data: dict[str, Any] = self.validated_data
        return {
            "q": data.get("q", ""),
            "brand_slug": data.get("brand", ""),
            "category_slug": data.get("category", ""),
            "condition_min": data.get("condition_min", ""),
            "price_max": data.get("price_max"),
            "featured": data.get("featured", False),
            "new_this_week": data.get("new_this_week", False),
        }


class SavedCardSerializer(ListingSerializer):
    """A saved piece: the shop card plus when it was saved."""

    saved_at = serializers.DateTimeField(read_only=True)

    class Meta(ListingSerializer.Meta):
        fields = (*ListingSerializer.Meta.fields, "saved_at")


class SavedSerializer(serializers.Serializer[Any]):
    """The answer to saving a piece."""

    listing_id = serializers.UUIDField()
    saved_at = serializers.DateTimeField(source="created_at")


class DropSerializer(serializers.ModelSerializer[Any]):
    """A drop as the shop shows it. Times are when it opens to list members
    (``early_access_at``), to everyone (``opens_at``), and when it closes."""

    phase = serializers.SerializerMethodField(
        help_text="upcoming, members (list members only), open, or closed."
    )
    early_access_at = serializers.DateTimeField(source="early_at")
    opens_at = serializers.DateTimeField(source="public_at")
    lot_count = serializers.IntegerField(help_text="How many lots it has, sold or not.")
    sold_count = serializers.IntegerField(
        help_text='How many of its lots have sold, for "What sold · 8 of 8" (E20).'
    )

    class Meta:
        model = Drop
        fields: tuple[str, ...] = (
            "number",
            "name",
            "description",
            "phase",
            "early_access_at",
            "opens_at",
            "closes_at",
            "lot_count",
            "sold_count",
        )

    @extend_schema_field(serializers.ChoiceField(choices=["upcoming", "members", "open", "closed"]))
    def get_phase(self, drop: Any) -> str:
        return str(drop.phase())


class LotSerializer(ListingSerializer):
    lot_number = serializers.IntegerField(source="drop_lot.lot_number")
    sold_at = serializers.DateTimeField(
        read_only=True, allow_null=True, help_text="When the lot sold; null while for sale."
    )

    class Meta(ListingSerializer.Meta):
        fields = (*ListingSerializer.Meta.fields, "lot_number", "sold_at")


class DropPageSerializer(DropSerializer):
    you_have_early_access = serializers.SerializerMethodField(
        help_text="True for a logged-in, confirmed mailing-list member."
    )
    lots = serializers.SerializerMethodField(
        help_text="The lots the viewer may see now, in lot order: for sale (`status` live) "
        "or sold (`status` sold, with `sold_at`). Empty before the viewer may see them."
    )

    class Meta(DropSerializer.Meta):
        fields = (*DropSerializer.Meta.fields, "you_have_early_access", "lots")

    def get_you_have_early_access(self, drop: Any) -> bool:
        return bool(self.context.get("early_access"))

    @extend_schema_field(LotSerializer(many=True))
    def get_lots(self, drop: Any) -> Any:
        return LotSerializer(self.context["lots"], many=True).data


# ---------- the selling desk (build E65) ----------


class BestOfferSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField()
    conversation_id = serializers.UUIDField(
        help_text="Build E66: where she answers it (the site's /messages/{id})."
    )
    amount = MoneySerializer(source="money")
    expires_at = serializers.DateTimeField()


class MyListingSerializer(ListingSerializer):
    """One of her listings on her selling desk: as buyers see it, plus what only she sees."""

    floor = serializers.SerializerMethodField(
        help_text="Her lowest price: offers below it are declined for her. Only she sees it."
    )
    takes_offers = serializers.BooleanField(help_text="“Let buyers make offers” (E62).")
    open_offers = serializers.IntegerField(
        help_text="Buyers' offers waiting for her answer (open, not past their time)."
    )
    best_offer = serializers.SerializerMethodField(
        help_text="The highest of those offers, or null."
    )
    drop_number = serializers.IntegerField(allow_null=True)
    submission_id = serializers.UUIDField(
        allow_null=True, help_text="Her bag in the sell flow, when she listed it from there."
    )

    class Meta(ListingSerializer.Meta):
        fields = (
            *ListingSerializer.Meta.fields,
            "floor",
            "takes_offers",
            "open_offers",
            "best_offer",
            "drop_number",
            "submission_id",
            "updated_at",
        )

    @extend_schema_field(MoneySerializer(allow_null=True))
    def get_floor(self, listing: Listing) -> Any:
        if listing.floor_minor is None:
            return None
        from apps.platform.core.money import Money

        return MoneySerializer(Money(listing.floor_minor, listing.currency)).data

    @extend_schema_field(BestOfferSerializer(allow_null=True))
    def get_best_offer(self, listing: Listing) -> Any:
        if not getattr(listing, "open_offers", 0):
            return None
        from django.db.models.functions import Now

        from apps.shop.offers.enums import OfferStatus, Party

        offer = (
            listing.offers.filter(
                status=OfferStatus.OPEN, from_party=Party.BUYER, expires_at__gt=Now()
            )
            .order_by("-amount_minor", "expires_at")
            .first()
        )
        return BestOfferSerializer(offer).data if offer else None


class DeskSummarySerializer(serializers.Serializer[Any]):
    live = serializers.IntegerField(help_text="On sale now.")
    sold = serializers.IntegerField()
    open_offers = serializers.IntegerField(help_text="Buyers' offers waiting for her answer.")
    in_vault = serializers.IntegerField(
        help_text="Her pieces kept in the vault and not for sale (build E76)."
    )
