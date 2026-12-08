"""Listing house stock in the admin site.

Draft a listing for a piece, then publish it with the action on the list page.
Its asking price can change while it is open; every change is kept in its price
history. Withdraw it to take it off sale. Listings are never deleted.

Every save and action goes through ``services``, which check the rules and
record audit events. The price explainer's adjustments ("Complete set, +$300") are
edited in their own table on the listing's page; each row saved is audited too.
"""

from typing import Any

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import ActionLocation
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.urls import URLPattern, path
from django.utils.safestring import SafeString

from apps.inventory.pieces.admin import first_photo_url
from apps.platform.audit import services as audit
from apps.platform.core.admin_badges import PLAIN, TONES, badge, status_column, thumbnail
from apps.platform.core.admin_dollars import DollarsAdmin
from apps.platform.core.admin_look import ModelAdmin, TabularInline
from apps.platform.core.admin_passport import passport_cell, search_by_passport
from apps.platform.core.exceptions import AppError
from apps.shop.listings import admin_import, services
from apps.shop.listings.enums import OPEN_STATUSES
from apps.shop.listings.models import (
    Drop,
    DropLot,
    Listing,
    ListingPriceAdjustment,
    ListingPriceChange,
)
from apps.users.accounts.models import User


def _staff(request: HttpRequest) -> User:
    return request.user  # type: ignore[return-value]


class ListingForm(forms.ModelForm):  # type: ignore[type-arg]
    class Meta:
        model = Listing
        fields = ("piece", "fulfilment", "ask_minor", "is_featured")

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        piece = data.get("piece")
        if (
            self.instance._state.adding
            and piece is not None
            and Listing.objects.filter(piece=piece, status__in=OPEN_STATUSES).exists()
        ):
            self.add_error("piece", "This piece already has an open listing. Withdraw it first.")
        return data


class PriceChangeInline(TabularInline):  # type: ignore[type-arg]
    model = ListingPriceChange
    fields = ("changed_at", "change", "changed_by")
    readonly_fields = fields
    extra = 0
    can_delete = False
    verbose_name_plural = "price history"

    @admin.display(description="price")
    def change(self, row: ListingPriceChange) -> str:
        return str(row)

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class PriceAdjustmentInline(DollarsAdmin, TabularInline):  # type: ignore[type-arg]
    """The staff's lines of the price explainer, shown on the piece page in this order."""

    model = ListingPriceAdjustment
    fields = ("sort_order", "label", "direction", "amount_minor")
    dollar_fields = (("amount_minor", "Amount"),)
    extra = 0
    verbose_name_plural = "price explainer: adjustments"


@admin.register(Listing)
class ListingAdmin(DollarsAdmin, ModelAdmin):  # type: ignore[type-arg]
    form = ListingForm
    dollar_fields = (("ask_minor", "Asking price"),)
    # Build A2: passport first, as on the card.
    list_display = (
        "passport_no",
        "photo",
        "piece",
        "state",
        "price",
        "is_featured",
        "fulfilment",
        "published_at",
    )
    list_display_links = ("photo", "piece")
    list_filter = ("status", "is_featured", "fulfilment")
    list_select_related = ("piece", "piece__passport")
    state = status_column("status", TONES["listing_status"], "Status")

    def get_queryset(self, request: HttpRequest) -> QuerySet[Listing]:
        return super().get_queryset(request).prefetch_related("piece__photos")

    @admin.display(description="")
    def photo(self, listing: Listing) -> SafeString:
        return thumbnail(first_photo_url(listing.piece), listing.piece.title)

    @admin.display(description="Passport", ordering="piece__passport__passport_number")
    def passport_no(self, listing: Listing) -> SafeString:
        return passport_cell(getattr(listing.piece, "passport", None))

    def get_search_results(
        self, request: HttpRequest, queryset: QuerySet[Listing], search_term: str
    ) -> tuple[QuerySet[Listing], bool]:
        """The admin's own search, and the passport number however it is typed (A2)."""
        found, duplicates = super().get_search_results(request, queryset, search_term)
        number_path = "piece__passport__passport_number"
        by_passport = search_by_passport(queryset, found, search_term, number_path)
        return by_passport, duplicates

    search_fields = ("piece__title", "piece__brand__name", "piece__product_model__name")
    autocomplete_fields = ("piece",)
    inlines = (PriceChangeInline, PriceAdjustmentInline)
    actions = ("publish_selected", "withdraw_selected")

    def get_urls(self) -> list[URLPattern]:
        def import_stock(request: HttpRequest) -> HttpResponse:
            return admin_import.page(request, self.admin_site)

        own = [
            path(
                "import-stock/",
                self.admin_site.admin_view(import_stock),
                name="listings_listing_import_stock",
            )
        ]
        return own + super().get_urls()

    @admin.display(description="asking price", ordering="ask_minor")
    def price(self, listing: Listing) -> str:
        return str(listing.ask)

    def get_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        if obj is None:
            return ("piece", "fulfilment", "ask_minor", "is_featured")
        # The price box when it can change; otherwise the price, read in dollars.
        price = "ask_minor" if self.has_change_permission(request, obj) else "price"
        return ("piece", "seller", "state", "published_at", "fulfilment", price, "is_featured")

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        if obj is None:
            return ()
        # Change the piece or fulfilment by withdrawing and drafting a new listing.
        shown = ("piece", "seller", "state", "published_at", "fulfilment", "price")
        return shown if self.has_change_permission(request, obj) else (*shown, "is_featured")

    def get_actions(
        self, request: HttpRequest, action_location: Any = ActionLocation.CHANGE_LIST
    ) -> Any:
        actions = super().get_actions(request, action_location=action_location)
        actions.pop("delete_selected", None)  # listings are never deleted
        return actions

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if obj is not None and not obj.is_open:
            return False  # a closed listing is kept as it was
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        if change:
            services.change_ask(obj, ask_minor=form.cleaned_data["ask_minor"], by=_staff(request))
            if "is_featured" in form.changed_data:
                services.set_featured(
                    obj, featured=form.cleaned_data["is_featured"], by=_staff(request)
                )
        else:
            services.create_listing(obj, by=_staff(request))

    def save_formset(self, request: HttpRequest, form: Any, formset: Any, change: bool) -> None:
        audit.save_inline_rows(formset, by=_staff(request))

    def _each(
        self, request: HttpRequest, queryset: QuerySet[Listing], step: Any, done: str
    ) -> None:
        for listing in queryset.select_related("piece"):
            try:
                step(listing, by=_staff(request))
            except AppError as error:
                self.message_user(request, f"{listing.piece}: {error.message}", messages.ERROR)
            else:
                self.message_user(request, f"{done} {listing.piece}.")

    @admin.action(description="Publish the selected drafts", permissions=["change"])
    def publish_selected(self, request: HttpRequest, queryset: QuerySet[Listing]) -> None:
        self._each(request, queryset, services.publish_listing, "Published")

    @admin.action(description="Withdraw the selected listings", permissions=["change"])
    def withdraw_selected(self, request: HttpRequest, queryset: QuerySet[Listing]) -> None:
        self._each(request, queryset, services.withdraw_listing, "Withdrew")


class DropLotInline(TabularInline):  # type: ignore[type-arg]
    """The drop's lots. Locked once its early access has started."""

    model = DropLot
    fields = ("lot_number", "listing")
    autocomplete_fields = ("listing",)
    extra = 0

    def _locked(self, obj: Any) -> bool:
        return obj is not None and obj.phase() != "upcoming"

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return not self._locked(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return not self._locked(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return not self._locked(obj) and super().has_delete_permission(request, obj)


@admin.register(Drop)
class DropAdmin(ModelAdmin):  # type: ignore[type-arg]
    """Build a drop: its times and its lots. List members get in DROP_EARLY_HOURS early.

    The lots can change until early access starts. "Email the list" sends one email to
    every confirmed list member, once per drop.
    """

    list_display = ("number", "name", "phase_now", "public_at", "closes_at", "announced_at")
    search_fields = ("name",)
    fields = ("number", "name", "description", "public_at", "closes_at", "announced_at")
    readonly_fields = ("announced_at",)
    inlines = (DropLotInline,)
    actions = ("email_the_list",)

    @admin.display(description="Phase")
    def phase_now(self, drop: Drop) -> SafeString:
        phase = drop.phase()
        words = {
            "upcoming": "Upcoming",
            "members": "List members only",
            "open": "Open to everyone",
            "closed": "Closed",
        }
        return badge(words.get(phase, phase), TONES["drop_phase"].get(phase, PLAIN))

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        before = None if obj._state.adding else audit.snapshot(Drop.objects.get(pk=obj.pk))
        obj.full_clean()
        obj.save()
        audit.record_saved(obj, before=before, by=_staff(request))

    def save_formset(self, request: HttpRequest, form: Any, formset: Any, change: bool) -> None:
        audit.save_inline_rows(formset, by=_staff(request))

    @admin.action(description="Email the list about the selected drops", permissions=["change"])
    def email_the_list(self, request: HttpRequest, queryset: QuerySet[Drop]) -> None:
        for drop in queryset:
            try:
                sent, failed = services.announce_drop(drop, by=_staff(request))
            except AppError as error:
                self.message_user(request, f"{drop}: {error.message}", messages.ERROR)
                continue
            note = f" ({failed} could not be sent; see the logs)" if failed else ""
            self.message_user(request, f"{drop}: emailed {sent} list members{note}.")
