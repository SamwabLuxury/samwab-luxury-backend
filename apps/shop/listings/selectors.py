"""Reads of listings for the public API. Nothing here changes data.

The public sees live listings only, and never a piece found not authentic.
"""

from typing import Any

from django.db.models import Count, Exists, F, Max, OuterRef, Prefetch, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce, Now
from django.utils import timezone

from apps.inventory.catalog.models import Category
from apps.inventory.pieces.enums import ConditionGrade, CustodyStatus, VerificationStatus
from apps.inventory.pieces.models import Media, Piece
from apps.platform.core import policy
from apps.shop.listings import drops
from apps.shop.listings.enums import OPEN_STATUSES, ListingStatus
from apps.shop.listings.models import Drop, Listing, SavedListing
from apps.users.accounts.models import User

# Best first, as in the data model.
GRADES_BEST_FIRST = (
    ConditionGrade.NEW,
    ConditionGrade.EXCELLENT,
    ConditionGrade.VERY_GOOD,
    ConditionGrade.GOOD,
    ConditionGrade.FAIR,
)


def grades_at_least(lowest: str) -> list[str]:
    """``very_good`` gives new, excellent and very_good."""
    return [str(grade) for grade in GRADES_BEST_FIRST[: GRADES_BEST_FIRST.index(lowest) + 1]]


def public_listings(
    *,
    q: str = "",
    brand_slug: str = "",
    category_slug: str = "",
    condition_min: str = "",
    price_max: int | None = None,
    featured: bool = False,
    new_this_week: bool = False,
    include_sold: bool = False,
) -> QuerySet[Listing]:
    """Live listings with their piece, catalog rows and photos, for browse and detail pages.

    ``category_slug`` also matches the categories one level under it, so "Jewellery"
    shows bracelets. Every word of ``q`` must appear in the title, brand or design.
    """
    listings = (
        _matching(
            q=q,
            brand_slug=brand_slug,
            category_slug=category_slug,
            condition_min=condition_min,
            price_max=price_max,
            featured=featured,
            new_this_week=new_this_week,
            include_sold=include_sold,
        )
        .select_related(
            "piece__brand", "piece__category", "piece__product_model", "piece__passport"
        )
        .prefetch_related(
            Prefetch("piece__photos", queryset=Media.objects.order_by("sort_order", "id"))
        )
        # Until when a buyer's checkout holds the piece (shown as reserved_until).
        .annotate(
            held_until=Max(
                "order_items__order__hold_until",
                filter=Q(
                    order_items__order__status="pending_payment",
                    order_items__order__hold_until__gt=Now(),
                ),
            )
        )
    )
    return listings


def _matching(
    *,
    q: str = "",
    brand_slug: str = "",
    category_slug: str = "",
    condition_min: str = "",
    price_max: int | None = None,
    featured: bool = False,
    new_this_week: bool = False,
    include_sold: bool = False,
) -> QuerySet[Listing]:
    """The one place the shop's filters are applied: live (and sold, for the piece page
    only), not found not authentic, and matching every filter given. Plain rows, so
    counting them stays cheap."""
    statuses = [ListingStatus.LIVE, ListingStatus.SOLD] if include_sold else [ListingStatus.LIVE]
    listings = Listing.objects.filter(status__in=statuses).exclude(
        piece__verification_status=VerificationStatus.NOT_AUTHENTIC
    )
    if brand_slug:
        listings = listings.filter(piece__brand__slug=brand_slug)
    if category_slug:
        listings = listings.filter(
            Q(piece__category__slug=category_slug) | Q(piece__category__parent__slug=category_slug)
        )
    if condition_min:
        listings = listings.filter(piece__condition_grade__in=grades_at_least(condition_min))
    if price_max is not None:
        listings = listings.filter(ask_minor__lte=price_max)
    if featured:
        listings = listings.filter(is_featured=True)
    if new_this_week:
        listings = listings.filter(published_at__gte=timezone.now() - policy.NEW_THIS_WEEK)
    for word in q.split():
        listings = listings.filter(
            Q(piece__title__icontains=word)
            | Q(piece__brand__name__icontains=word)
            | Q(piece__product_model__name__icontains=word)
        )
    return listings


def saved_listings(user: User) -> QuerySet[Listing]:
    """The pieces a person saved that are still for sale, each with ``saved_at``.

    Built on ``visible_listings``, so a sold, withdrawn or not-authentic piece, or a
    drop lot she may not see yet, is left out, exactly as on the listing page.
    """
    saved_at = SavedListing.objects.filter(user=user, listing=OuterRef("pk")).values("created_at")[
        :1
    ]
    return (
        visible_listings(user).annotate(saved_at=Subquery(saved_at)).filter(saved_at__isnull=False)
    )


def shop_listings(**filters: Any) -> QuerySet[Listing]:
    """The normal shop: live listings not in a running drop (closed drops' lots are)."""
    return public_listings(**filters).filter(drops.in_normal_shop())


def shop_count(**filters: Any) -> int:
    """How many pieces the shop shows for these filters, on every page of the list."""
    return _matching(**filters).filter(drops.in_normal_shop()).count()


def shop_facets(**filters: Any) -> dict[str, Any]:
    """The total and a count per house and per top category, for the shop's filters.

    A house's count leaves out the brand filter, and a category's the category
    filter, so choosing Hermès still lists every house with its own count. A
    category under another (Bracelets) is counted in its top one (Jewellery), as the
    shop's category filter works. Houses and categories with nothing for sale are
    left out. Both lists are sorted by name.
    """
    in_shop = drops.in_normal_shop()
    brands = (
        _matching(**{**filters, "brand_slug": ""})
        .filter(in_shop)
        .values(slug=F("piece__brand__slug"), name=F("piece__brand__name"))
        .annotate(count=Count("id"))
        .order_by("name", "slug")
    )
    top = Coalesce("piece__category__parent", "piece__category")
    categories = (
        _matching(**{**filters, "category_slug": ""})
        .filter(in_shop)
        .annotate(top_id=top)
        .values("top_id")
        .annotate(count=Count("id"))
        .order_by()
    )
    names = {
        row["id"]: row
        for row in Category.objects.filter(id__in=[c["top_id"] for c in categories]).values(
            "id", "slug", "name"
        )
    }
    return {
        "total": shop_count(**filters),
        "brands": [dict(row) for row in brands],
        "categories": sorted(
            (
                {
                    "slug": names[c["top_id"]]["slug"],
                    "name": names[c["top_id"]]["name"],
                    "count": c["count"],
                }
                for c in categories
            ),
            key=lambda c: (c["name"], c["slug"]),
        ),
    }


def visible_listings(viewer: User | None) -> QuerySet[Listing]:
    """Live listings this person may open, drop lots included when their time has come."""
    return public_listings().filter(drops.visible_to(viewer))


def listing_pages(viewer: User | None) -> QuerySet[Listing]:
    """The piece pages this person may open: live ones, and sold ones so a sold piece
    keeps its page (E19). Only the piece page uses this; everything that offers a piece
    (shop, counts, saving, drops, checkout) still sees live listings only."""
    return public_listings(include_sold=True).filter(drops.visible_to(viewer))


def drops_with_counts() -> QuerySet[Drop]:
    """Drops with how many lots they have and how many of those have sold (E20)."""
    return Drop.objects.annotate(
        lot_count=Count("lots"),
        sold_count=Count("lots", filter=Q(lots__listing__status=ListingStatus.SOLD)),
    )


def running_drops() -> QuerySet[Drop]:
    """Drops not yet closed, soonest first, with how many lots each has."""
    return drops_with_counts().filter(closes_at__gt=Now()).order_by("public_at", "id")


def closed_drops() -> QuerySet[Drop]:
    """Drops that have closed, for the recap (E20). Paged newest first by the view."""
    return drops_with_counts().filter(closes_at__lte=Now())


def drop_lots(drop: Drop, viewer: User | None) -> QuerySet[Listing]:
    """The lots of a drop that this person may see now, in lot order: for sale or sold,
    so a lot that sells stays on its page marked sold, and a closed drop shows what
    sold (E20). Withdrawn lots are left out. Before a viewer may see the lots (the
    drop's early-hours rule), she sees none, sold or not."""
    return (
        listing_pages(viewer)
        .filter(drop_lot__drop=drop)
        .select_related("drop_lot")
        .order_by("drop_lot__lot_number")
    )


# ---------- her own listings, for the selling desk (build E65) ----------

# What she sees on her desk: never drafts (staff's), everything after.
DESK_STATUSES = (
    ListingStatus.LIVE,
    ListingStatus.MATCHED,
    ListingStatus.SOLD,
    ListingStatus.WITHDRAWN,
    ListingStatus.EXPIRED,
)


def _open_offers_to_seller() -> Q:
    """Offers waiting for her answer: a buyer's, open and not yet past their time."""
    from apps.shop.offers.enums import OfferStatus, Party

    return Q(
        offers__status=OfferStatus.OPEN,
        offers__from_party=Party.BUYER,
        offers__expires_at__gt=Now(),
    )


def my_listings(user: User) -> QuerySet[Listing]:
    """Her listings (the view orders them by last change), each with ``open_offers`` (buyers'
    offers waiting for her), ``drop_number`` and ``submission_id`` (her bag in the sell flow)."""
    from apps.inventory.submissions.models import SellSubmission

    submission = SellSubmission.objects.filter(piece_id=OuterRef("piece_id")).values("id")[:1]
    return (
        Listing.objects.filter(seller=user, status__in=DESK_STATUSES)
        .select_related(
            "piece__brand", "piece__category", "piece__product_model", "piece__passport"
        )
        .prefetch_related(
            Prefetch("piece__photos", queryset=Media.objects.order_by("sort_order", "id"))
        )
        .annotate(
            open_offers=Count("offers", filter=_open_offers_to_seller(), distinct=True),
            drop_number=F("drop_lot__drop__number"),
            submission_id=Subquery(submission),
        )
    )


def my_vault_pieces(user: User) -> QuerySet[Piece]:
    """Pieces of hers that sit in the vault and aren't for sale (build E76): the desk's
    "In Vault 1 · not listed" rows.

    Hers: staff made her the owner (a piece she sent in), or she bought it and chose to
    keep it in the vault (paid or final, not refunded). Ownership doesn't move with a sale
    yet (the ledger, roadmap build 17), so the order says it. Not here: a piece with an open
    listing (it is on the desk already) and one she bought to take away, which waits for her
    courier or her visit (My Vault shows it)."""
    from apps.shop.orders.enums import DeliveryChoice, OrderStatus
    from apps.shop.orders.models import OrderItem

    kept = OrderItem.objects.filter(
        piece=OuterRef("pk"),
        order__buyer=user,
        order__delivery_choice=DeliveryChoice.KEEP_IN_VAULT,
        order__status__in=(OrderStatus.PAID, OrderStatus.DELIVERED, OrderStatus.COMPLETED),
    )
    return (
        Piece.objects.filter(custody_status=CustodyStatus.IN_VAULT)
        .filter(Q(current_owner=user) | Q(Exists(kept)))
        .exclude(listings__status__in=OPEN_STATUSES)
        .select_related("brand", "category", "product_model", "passport")
        .prefetch_related(Prefetch("photos", queryset=Media.objects.order_by("sort_order", "id")))
        .distinct()
        .order_by("-updated_at", "-id")
    )


def desk_summary(user: User) -> dict[str, int]:
    """The desk's counts: on sale, sold, buyers' offers waiting for her, and her pieces
    kept in the vault and not for sale (build E76)."""
    from apps.shop.offers.enums import OfferStatus, Party
    from apps.shop.offers.models import Offer

    mine = Listing.objects.filter(seller=user)
    return {
        "in_vault": my_vault_pieces(user).count(),
        "live": mine.filter(status__in=(ListingStatus.LIVE, ListingStatus.MATCHED)).count(),
        "sold": mine.filter(status=ListingStatus.SOLD).count(),
        "open_offers": Offer.objects.filter(
            listing__seller=user,
            status=OfferStatus.OPEN,
            from_party=Party.BUYER,
            expires_at__gt=timezone.now(),
        ).count(),
    }
