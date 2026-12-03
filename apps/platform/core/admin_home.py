"""The admin home page: the day's numbers and each person's task buttons (build E16).

``home`` is unfold's DASHBOARD_CALLBACK. It adds two things to the page:

- ``numbers``: pieces for sale now, paid orders, money taken this month, people on
  the mailing list. Everyone on staff sees them; they are counts, not records.
- ``tasks``: one button per job the person may do, so a new member of staff starts
  from "Add a new piece" rather than from a list of database tables. A button shows
  only if the person's role has the permission its screen needs.

- ``attention`` (E23): work waiting for this person, as counts with a link to the
  list that holds it: pieces waiting for a check (reviewers), pieces arrived at
  intake (intake staff), drafts not yet published, orders waiting for payment, legal
  texts still on placeholder. Only what the person may act on or see, and only when
  the count is above zero; with nothing waiting the page says "All clear".

Models are looked up by name so this platform module does not import shop apps.
"""

from typing import Any

from django.apps import apps
from django.db.models import Q, QuerySet, Sum
from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone

from apps.platform.core.money import Money

# title, what it is for, icon, permission needed, admin page, extra query
TASKS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "Add a new piece",
        "Book in an item that has arrived.",
        "diamond",
        "pieces.add_piece",
        "admin:pieces_piece_add",
        "",
    ),
    (
        "Import stock",
        "Upload the stock sheet and photos: pieces arrive as drafts.",
        "upload_file",
        "listings.add_listing",
        "admin:listings_listing_import_stock",
        "",
    ),
    (
        "Put a piece up for sale",
        "Set its price and publish it.",
        "sell",
        "listings.add_listing",
        "admin:listings_listing_add",
        "",
    ),
    (
        "Start a drop",
        "Plan a timed release of several pieces.",
        "event",
        "listings.add_drop",
        "admin:listings_drop_add",
        "",
    ),
    (
        "Check pieces",
        "Record whether a piece is authentic. That issues its passport.",
        "verified",
        "passports.verify_passport",
        "admin:pieces_piece_changelist",
        "?verification_status__exact=unverified",
    ),
    (
        "Write a condition report",
        "Grade a piece and list its flaws for its passport.",
        "fact_check",
        "passports.add_conditionreport",
        "admin:passports_conditionreport_add",
        "",
    ),
    (
        "Record a past sale",
        "Save a sale elsewhere to guide our prices.",
        "query_stats",
        "catalog.add_comparablesale",
        "admin:catalog_comparablesale_add",
        "",
    ),
    (
        "Paid orders",
        "Orders that have been paid for.",
        "shopping_bag",
        "orders.view_order",
        "admin:orders_order_changelist",
        "?paid_at__isnull=False",
    ),
    (
        "Pieces for sale",
        "Everything live in the shop now.",
        "storefront",
        "listings.view_listing",
        "admin:listings_listing_changelist",
        "?status__exact=live",
    ),
    (
        "Mailing list",
        "People who asked to hear about drops.",
        "mail",
        "mailing_list.view_listmember",
        "admin:mailing_list_listmember_changelist",
        "?status__exact=confirmed",
    ),
)


def _pieces_waiting_for_a_check() -> QuerySet[Any]:
    return apps.get_model("pieces", "Piece").objects.filter(verification_status="unverified")


def _pieces_at_intake() -> QuerySet[Any]:
    return apps.get_model("pieces", "Piece").objects.filter(custody_status="at_intake")


def _draft_listings() -> QuerySet[Any]:
    return apps.get_model("listings", "Listing").objects.filter(status="draft")


def _orders_waiting() -> QuerySet[Any]:
    return apps.get_model("orders", "Order").objects.filter(status="pending_payment")


def _orders_waiting_for_courier() -> QuerySet[Any]:
    """Paid orders whose buyer booked her courier, not yet handed over (build E31)."""
    return apps.get_model("orders", "Order").objects.filter(
        status="paid", shipments__direction="vault_to_buyer", shipments__collected_at__isnull=True
    )


def _placeholder_texts() -> QuerySet[Any]:
    document = apps.get_model("legal", "LegalDocument")
    in_force = document.objects.filter(effective_at__isnull=False, retired_at__isnull=True)
    return document.objects.filter(
        Q(effective_at__isnull=True, body__contains="[PLACEHOLDER"),
        ~Q(kind__in=in_force.values("kind")),
    )


# title, permission needed, admin list, query, what counts
ATTENTION: tuple[tuple[str, str, str, str, Any], ...] = (
    (
        "Pieces waiting for a check",
        "passports.verify_passport",
        "admin:pieces_piece_changelist",
        "?verification_status__exact=unverified",
        _pieces_waiting_for_a_check,
    ),
    (
        "Pieces arrived at intake",
        "pieces.change_piece",
        "admin:pieces_piece_changelist",
        "?custody_status__exact=at_intake",
        _pieces_at_intake,
    ),
    (
        "Pieces for sale still in draft",
        "listings.change_listing",
        "admin:listings_listing_changelist",
        "?status__exact=draft",
        _draft_listings,
    ),
    (
        "Orders waiting for payment",
        "orders.view_order",
        "admin:orders_order_changelist",
        "?status__exact=pending_payment",
        _orders_waiting,
    ),
    (
        "Orders waiting for their courier",
        "orders.hand_over_order",
        "admin:orders_order_changelist",
        "?status__exact=paid",
        _orders_waiting_for_courier,
    ),
    (
        "Legal texts still on placeholder",
        "legal.change_legaldocument",
        "admin:legal_legaldocument_changelist",
        "",
        _placeholder_texts,
    ),
)


def attention_for(request: HttpRequest) -> list[dict[str, Any]]:
    user = request.user
    rows = []
    for title, perm, page, query, waiting in ATTENTION:
        if not user.has_perm(perm):
            continue
        count = waiting().count()
        if count:
            rows.append({"title": title, "count": count, "link": reverse(page) + query})
    return rows


def numbers() -> dict[str, int]:
    listing = apps.get_model("listings", "Listing")
    order = apps.get_model("orders", "Order")
    member = apps.get_model("mailing_list", "ListMember")
    now = timezone.localtime()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    paid = order.objects.filter(paid_at__isnull=False)
    return {
        "live_pieces": listing.objects.filter(status="live").count(),
        "paid_orders": paid.count(),
        "sales_this_month": paid.filter(paid_at__gte=month_start).aggregate(
            total=Sum("total_minor")
        )["total"]
        or 0,
        "list_members": member.objects.filter(status="confirmed").count(),
    }


def tasks_for(request: HttpRequest) -> list[dict[str, str]]:
    user = request.user
    return [
        {"title": title, "description": about, "icon": icon, "link": reverse(page) + query}
        for title, about, icon, perm, page, query in TASKS
        if user.has_perm(perm)
    ]


def home(request: HttpRequest, context: dict[str, Any]) -> dict[str, Any]:
    figures = numbers()
    context.update(
        {
            "numbers": figures,
            "sales_this_month_text": str(Money(figures["sales_this_month"])),
            "tasks": tasks_for(request),
            "attention": attention_for(request),
        }
    )
    return context
