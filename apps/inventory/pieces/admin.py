"""Piece screens for staff: register house stock and consigned pieces, and fix their details.

Statuses are shown but never edited here: they move only through the state
machine (``services.move_custody`` and ``services.set_verification``). Saves go
through the piece services, which record audit events; a change to the materials
is recorded as one event on the piece.

Photos are added on the piece's page. Each upload is checked and cleaned by
``photos.prepare`` while the form is validated, so a refused file shows its
message on the form; saving goes through ``services.add_photo``, ``update_photo``
and ``delete_photo``.
"""

from decimal import Decimal
from typing import Any, ClassVar

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import ActionLocation
from django.db.models import Prefetch, QuerySet
from django.http import HttpRequest, HttpResponse
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from apps.inventory.pieces import photos, services
from apps.inventory.pieces.enums import CustodyStatus, VerificationStatus
from apps.inventory.pieces.models import Media, Piece, PieceMaterial
from apps.platform.core.admin_badges import PLAIN, TONES, badge, status_column, thumbnail
from apps.platform.core.admin_dollars import DollarsAdmin
from apps.platform.core.admin_look import DecimalInput, ModelAdmin, TabularInline
from apps.platform.core.admin_passport import passport_cell, search_by_passport
from apps.platform.core.exceptions import AppError
from apps.platform.core.storage import PhotoStorageError, photo_links
from apps.users.accounts.models import User


class PieceMaterialInline(TabularInline):  # type: ignore[type-arg]
    model = PieceMaterial
    extra = 1
    autocomplete_fields = ("material",)
    verbose_name = "material"
    verbose_name_plural = "materials"


class PhotoForm(forms.ModelForm):  # type: ignore[type-arg]
    upload = forms.FileField(required=False, label="Photo")
    # New photos always go last; the order is for moving saved ones.
    sort_order = forms.IntegerField(required=False, min_value=0, max_value=32767, label="order")

    class Meta:
        model = Media
        fields = ("kind", "sort_order", "label", "caption")
        labels: ClassVar[dict[str, str]] = {
            "label": "name (optional)",
            "caption": "note (optional)",
        }
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "label": forms.TextInput(attrs={"size": 14, "placeholder": "Stamp"}),
            "caption": forms.Textarea(attrs={"rows": 2, "cols": 32}),
        }

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        upload = data.get("upload")
        if self.instance._state.adding:
            if upload is None:
                self.add_error("upload", "Choose a photo to upload.")
            else:
                try:
                    self.prepared = photos.prepare(upload)
                except photos.PhotoRejectedError as refused:
                    self.add_error("upload", refused.message)
        elif upload is not None:
            self.add_error("upload", "To use another picture, delete this photo and add a new one.")
        return data


class PhotoInline(TabularInline):  # type: ignore[type-arg]
    model = Media
    form = PhotoForm
    extra = 1
    fields = ("preview", "upload", "kind", "sort_order", "label", "caption")
    readonly_fields = ("preview",)
    verbose_name = "photo"
    verbose_name_plural = "photos (JPEG, PNG, WebP or HEIC; location data is removed)"

    @admin.display(description="preview")
    def preview(self, media: Media) -> str:
        if media._state.adding:  # a new row: nothing uploaded yet
            return "-"
        return format_html('<img src="{}" alt="" style="height:80px">', media.file.url)


def first_photo_url(piece: Piece) -> str | None:
    """The thumbnail of the piece's first photo, listing photos first.

    Reads ``piece.photos`` as prefetched by the list, so a page of pieces costs one
    query for all their photos.
    """
    photos_ = sorted(piece.photos.all(), key=lambda m: (m.kind != "listing", m.sort_order))
    return photo_links(str(photos_[0].file.name))["thumb"] if photos_ else None


MEASUREMENTS = ("length_cm", "height_cm", "depth_cm", "handle_drop_cm", "strap_drop_cm")


def _measurement_box(label: str) -> forms.DecimalField:
    return forms.DecimalField(
        required=False,
        label=f"{label} (cm)",
        min_value=Decimal("0.1"),
        max_value=Decimal("500"),
        max_digits=4,
        decimal_places=1,
        widget=DecimalInput(attrs={"step": "0.1", "inputmode": "decimal"}),
    )


class PieceForm(forms.ModelForm):  # type: ignore[type-arg]
    """The piece form, with the bag's measurements as plain boxes (build E37).

    Each box reads and writes one key of ``attributes`` (``height_cm`` and so on), the
    keys the piece page's size guide shows. An empty box removes its key. The boxes
    win over the same key typed in the attributes JSON.
    """

    length_cm = _measurement_box("Length")
    height_cm = _measurement_box("Height")
    depth_cm = _measurement_box("Depth")
    handle_drop_cm = _measurement_box("Handle drop")
    strap_drop_cm = _measurement_box("Strap drop")

    class Meta:
        model = Piece
        fields = ("attributes",)  # the admin's fieldsets add the rest

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        saved = self.instance.attributes if isinstance(self.instance.attributes, dict) else {}
        for key in MEASUREMENTS:
            value = saved.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):
                self.initial.setdefault(key, value)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        attributes = data.get("attributes")
        if not isinstance(attributes, dict):
            return data  # the attributes box shows its own error
        merged = dict(attributes)
        for key in MEASUREMENTS:
            if key in self.errors:
                continue
            value: Decimal | None = data.get(key)
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = int(value) if value == value.to_integral_value() else float(value)
        data["attributes"] = merged
        return data


# Plain labels for fields whose model name reads badly (no migration needed).
LABELS = {
    "hs_code": "HS code (customs)",
    "serial_or_date_code": "Serial or date code",
    "storage_free_until": "Storage free until",
    "production_year": "Year made",
}


@admin.register(Piece)
class PieceAdmin(DollarsAdmin, ModelAdmin):  # type: ignore[type-arg]
    form = PieceForm
    dollar_fields = (("acquisition_cost_minor", "What we paid for it"),)
    # Build A2: passport first, as on the card ("Nº 0000 49").
    list_display = (
        "passport_no",
        "photo",
        "title",
        "verification",
        "custody",
        "brand",
        "category",
        "source",
        "current_owner",
    )
    list_display_links = ("photo", "title")
    list_filter = ("source", "verification_status", "custody_status", "category", "brand")
    list_select_related = ("brand", "category", "category__parent", "current_owner", "passport")
    search_fields = (
        "title",
        "brand__name",
        "product_model__name",
        "serial_or_date_code",
        "stock_code",
    )
    autocomplete_fields = ("brand", "category", "product_model", "current_owner")
    inlines = (PieceMaterialInline, PhotoInline)
    readonly_fields = ("verification", "custody", "created_at", "updated_at")
    actions = (
        "mark_in_transit",
        "mark_received",
        "put_in_vault",
        "run_steps",
        "verify_selected",
        "mark_not_authentic_selected",
    )
    fieldsets = (
        (None, {"fields": ("title", "brand", "category", "product_model", "description")}),
        (
            "Details",
            {
                "fields": (
                    "department",
                    "size_system",
                    "size_label",
                    "production_year",
                    "condition_grade",
                    "attributes",
                )
            },
        ),
        (
            "Measurements, in cm (for the size guide on the piece page)",
            {
                "description": "Measured by hand. Leave a box empty if it does not apply.",
                "fields": (
                    ("length_cm", "height_cm", "depth_cm"),
                    ("handle_drop_cm", "strap_drop_cm"),
                ),
            },
        ),
        (
            "Origin and ownership",
            {
                "fields": (
                    "stock_code",
                    "source",
                    "current_owner",
                    "home_country",
                    "acquisition_cost_minor",
                    "authentication_basis",
                    "checked_with",
                    "check_reference",
                )
            },
        ),
        (
            "Staff only",
            {"fields": ("vault_shelf", "serial_or_date_code", "hs_code", "storage_free_until")},
        ),
        (
            "Status",
            {"fields": ("verification", "custody", "created_at", "updated_at")},
        ),
    )

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def get_actions(
        self, request: HttpRequest, action_location: Any = ActionLocation.CHANGE_LIST
    ) -> Any:
        actions = super().get_actions(request, action_location=action_location)
        actions.pop("delete_selected", None)  # pieces are never deleted
        return actions

    # ---------- custody moves (E7a) ----------
    # Until the custody build (16) records custody events with a site, a shelf and a
    # seal number, staff move a piece along its path here. Each step goes through
    # ``services.move_custody``: the state machine checks it and the audit log keeps it.

    @admin.action(description="Mark on its way to the vault", permissions=["change"])
    def mark_in_transit(self, request: HttpRequest, queryset: QuerySet[Piece]) -> None:
        self._move(request, queryset, CustodyStatus.IN_TRANSIT, "is on its way to the vault")

    @admin.action(description="Received at intake", permissions=["change"])
    def mark_received(self, request: HttpRequest, queryset: QuerySet[Piece]) -> None:
        self._move(request, queryset, CustodyStatus.AT_INTAKE, "was received at intake")

    @admin.action(description="Put in the vault", permissions=["change"])
    def put_in_vault(self, request: HttpRequest, queryset: QuerySet[Piece]) -> None:
        self._move(request, queryset, CustodyStatus.IN_VAULT, "is in the vault")

    def _move(self, request: HttpRequest, queryset: QuerySet[Piece], to: str, done: str) -> None:
        staff: User = request.user  # type: ignore[assignment]
        for piece in queryset:
            if to == CustodyStatus.IN_TRANSIT and piece.custody_status != CustodyStatus.WITH_OWNER:
                # A piece leaving the vault is a sale handed to a courier: orders do that.
                refused = "only a piece still with its owner can be marked on its way to the vault."
                self.message_user(request, f"{piece}: {refused}", messages.ERROR)
                continue
            try:
                services.move_custody(piece, to=to, by=staff)
            except AppError:
                self.message_user(request, f"{piece}: {_why_not(piece)}", messages.ERROR)
            else:
                self.message_user(request, f"{piece} {done}.")

    # ---------- several steps at once (build E25) ----------
    # The lead, 1 Dec: running the four steps one after the other is too slow. This
    # action shows them as checkboxes; the ticked ones run in path order on every
    # selected piece, each through the same service as its own action, so each is
    # still checked and recorded on its own. A step a piece has already passed is
    # skipped; a step that cannot happen stops that piece only.

    @admin.action(description="Run several steps…", permissions=["change"])
    def run_steps(self, request: HttpRequest, queryset: QuerySet[Piece]) -> HttpResponse | None:
        can_verify = self.has_verify_permission(request)
        offered = [step for step in STEPS if step[0] != "verify" or can_verify]
        if request.POST.get("run") == "yes":
            chosen = set(request.POST.getlist("steps"))
            ticked = [step for step in offered if step[0] in chosen]
            if ticked:
                staff: User = request.user  # type: ignore[assignment]
                for piece in queryset:
                    self._run_on(request, piece, ticked, staff)
                return None
            error = "Tick at least one step."
        else:
            error = ""
        context = {
            **self.admin_site.each_context(request),
            "title": "Run several steps",
            "opts": self.model._meta,
            "pieces": list(queryset),
            "steps": offered,
            "error": error,
            "action": "run_steps",
        }
        return TemplateResponse(request, "admin/pieces/run_steps.html", context)

    def _run_on(
        self, request: HttpRequest, piece: Piece, ticked: list[tuple[str, str, str]], staff: User
    ) -> None:
        from apps.inventory.passports import services as passports

        done: list[str] = []
        for key, label, said in ticked:
            if key == "verify":
                if piece.verification_status != VerificationStatus.UNVERIFIED:
                    shown = piece.get_verification_status_display().lower()
                    done.append(f"the check result is already recorded ({shown})")
                    continue
                passport = passports.verify(piece, by=staff)
                done.append(f"{said} (passport Nº {passport.printed_number})")
                continue
            if _passed(piece, key):
                continue
            try:
                services.move_custody(piece, to=key, by=staff)
            except AppError:
                stop = f"stopped at \u201c{label}\u201d: {_why_not(piece)}"
                self.message_user(request, f"{piece}: {', '.join([*done, stop])}", messages.ERROR)
                return
            done.append(said)
        if done:
            self.message_user(request, f"{piece}: {', '.join(done)}.")
        else:
            self.message_user(request, f"{piece}: nothing to do, every ticked step is done.")

    # ---------- looks (build E23): photos, badges, the "at a glance" panel ----------

    verification = status_column("verification_status", TONES["verification_status"], "Check")
    custody = status_column("custody_status", TONES["custody_status"], "Where it is")

    def get_queryset(self, request: HttpRequest) -> QuerySet[Piece]:
        return (
            super()
            .get_queryset(request)
            .prefetch_related(Prefetch("photos", queryset=Media.objects.order_by("sort_order")))
        )

    @admin.display(description="")
    def photo(self, piece: Piece) -> SafeString:
        return thumbnail(first_photo_url(piece), piece.title)

    @admin.display(description="Passport", ordering="passport__passport_number")
    def passport_no(self, piece: Piece) -> SafeString:
        return passport_cell(getattr(piece, "passport", None))

    def get_search_results(
        self, request: HttpRequest, queryset: QuerySet[Piece], search_term: str
    ) -> tuple[QuerySet[Piece], bool]:
        """The admin's own search, and the passport number however it is typed (A2)."""
        found, duplicates = super().get_search_results(request, queryset, search_term)
        by_passport = search_by_passport(queryset, found, search_term, "passport__passport_number")
        return by_passport, duplicates

    def formfield_for_dbfield(self, db_field: Any, request: HttpRequest, **kwargs: Any) -> Any:
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if field is not None and db_field.name in LABELS:
            field.label = LABELS[db_field.name]
        return field

    def get_fieldsets(self, request: HttpRequest, obj: Any = None) -> Any:
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None:
            return fieldsets
        return (("At a glance", {"fields": ("at_a_glance",)}), *fieldsets)

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        return (*super().get_readonly_fields(request, obj), "at_a_glance")

    @admin.display(description="")
    def at_a_glance(self, piece: Piece) -> SafeString:
        """Photos, status badges, and links to the passport and the open listing."""
        photos_ = list(piece.photos.order_by("sort_order")[:5])
        strip = (
            format_html_join(
                "",
                "{}",
                (
                    (thumbnail(photo_links(str(m.file.name))["thumb"], piece.title, 96),)
                    for m in photos_
                ),
            )
            if photos_
            else thumbnail(None, piece.title, 96)
        )
        badges = [
            badge(
                piece.get_verification_status_display(),
                TONES["verification_status"].get(piece.verification_status, PLAIN),
            ),
            badge(
                piece.get_custody_status_display(),
                TONES["custody_status"].get(piece.custody_status, PLAIN),
            ),
        ]
        if piece.condition_grade:
            badges.append(badge(f"Grade: {piece.get_condition_grade_display()}", "primary"))
        return format_html(
            '<div class="samwab-glance"><div class="samwab-glance-photos">{}</div>'
            '<div class="samwab-glance-badges">{}</div>'
            '<div class="samwab-glance-links">{}</div></div>',
            strip,
            format_html_join(" ", "{}", ((b,) for b in badges)),
            format_html_join(" · ", "{}", ((link,) for link in self._links(piece))),
        )

    @staticmethod
    def _links(piece: Piece) -> list[SafeString]:
        links = []
        passport = getattr(piece, "passport", None)
        if passport is not None:
            public = reverse("passports:passport", args=[passport.public_code])
            links.append(
                format_html(
                    '<a class="text-link" href="{}" target="_blank">{} (public page)</a>',
                    public,
                    passport,
                )
            )
        listing = piece.listings.filter(status__in=("draft", "live")).first()
        if listing is not None:
            page = reverse("admin:listings_listing_change", args=[listing.pk])
            links.append(
                format_html(
                    '<a class="text-link" href="{}">For sale at {} ({})</a>',
                    page,
                    listing.ask,
                    listing.get_status_display().lower(),
                )
            )
        return links or [format_html("{}", "No passport or listing yet.")]

    # ---------- the check result (build 15) ----------
    # Verifying issues the piece's passport in the same step (passports app). Only
    # people allowed to verify (the reviewer role) see these two actions.

    def has_verify_permission(self, request: HttpRequest) -> bool:
        return request.user.has_perm("passports.verify_passport")

    @admin.action(description="Verified authentic: issue the passport", permissions=["verify"])
    def verify_selected(self, request: HttpRequest, queryset: QuerySet[Piece]) -> None:
        from apps.inventory.passports import services as passports

        staff: User = request.user  # type: ignore[assignment]
        for piece in queryset:
            if self._result_already_recorded(request, piece):
                continue
            passport = passports.verify(piece, by=staff)
            self.message_user(request, f"{piece} is verified: passport {passport} issued.")

    @admin.action(description="Not authentic", permissions=["verify"])
    def mark_not_authentic_selected(self, request: HttpRequest, queryset: QuerySet[Piece]) -> None:
        from apps.inventory.passports import services as passports

        staff: User = request.user  # type: ignore[assignment]
        for piece in queryset:
            if self._result_already_recorded(request, piece):
                continue
            passports.mark_not_authentic(piece, by=staff)
            self.message_user(request, f"{piece} is recorded as not authentic.", messages.WARNING)

    def _result_already_recorded(self, request: HttpRequest, piece: Piece) -> bool:
        if piece.verification_status == VerificationStatus.UNVERIFIED:
            return False
        shown = piece.get_verification_status_display().lower()
        self.message_user(
            request,
            f"{piece}: the check result is already recorded ({shown}) and cannot change.",
            messages.ERROR,
        )
        return True

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        staff: User = request.user  # type: ignore[assignment]
        # The materials are saved after the piece (in save_related); remember them first.
        obj._materials_before = services.material_names(obj) if change else []
        if change:
            services.update_piece(obj, by=staff)
        else:
            services.register_piece(obj, by=staff)

    def save_related(self, request: HttpRequest, form: Any, formsets: Any, change: bool) -> None:
        super().save_related(request, form, formsets, change)
        staff: User = request.user  # type: ignore[assignment]
        piece = form.instance
        services.record_materials(piece, before=piece._materials_before, by=staff)

    def save_formset(self, request: HttpRequest, form: Any, formset: Any, change: bool) -> None:
        if formset.model is not Media:
            super().save_formset(request, form, formset, change)
            return
        staff: User = request.user  # type: ignore[assignment]
        # The admin writes its history from these lists, which formset.save() would fill.
        formset.new_objects, formset.changed_objects, formset.deleted_objects = [], [], []
        for photo_form in formset.deleted_forms:
            if photo_form.instance.pk:
                services.delete_photo(photo_form.instance, by=staff)
                formset.deleted_objects.append(photo_form.instance)
        for photo_form in formset.initial_forms:
            if photo_form not in formset.deleted_forms and photo_form.has_changed():
                data = photo_form.cleaned_data
                order = data["sort_order"]
                services.update_photo(
                    photo_form.instance,
                    kind=data["kind"],
                    sort_order=photo_form.initial["sort_order"] if order is None else order,
                    label=data.get("label", ""),
                    caption=data.get("caption", ""),
                    by=staff,
                )
                formset.changed_objects.append((photo_form.instance, photo_form.changed_data))
        for photo_form in formset.extra_forms:
            if photo_form not in formset.deleted_forms and photo_form.has_changed():
                try:
                    media = services.add_photo(
                        form.instance,
                        photo_form.prepared,
                        kind=photo_form.cleaned_data["kind"],
                        label=photo_form.cleaned_data.get("label", ""),
                        caption=photo_form.cleaned_data.get("caption", ""),
                        by=staff,
                    )
                except PhotoStorageError:
                    # Photo storage (Cloudinary) is down: the piece is saved, this photo is not.
                    self.message_user(
                        request,
                        "A photo could not be saved because photo storage did not answer. "
                        "Add it again in a moment.",
                        messages.ERROR,
                    )
                    continue
                formset.new_objects.append(media)


_NEXT_STEP = {
    CustodyStatus.WITH_OWNER: "it is with its owner. First: Mark on its way to the vault.",
    CustodyStatus.IN_TRANSIT: "it is on its way. First: Received at intake.",
    CustodyStatus.AT_INTAKE: "it is at intake. Next: Put in the vault.",
    CustodyStatus.IN_VAULT: "it is already in the vault.",
    CustodyStatus.WITH_BUYER: "it is with its buyer.",
}


# The steps "Run several steps…" offers, in path order: (value, label, what is said).
STEPS: tuple[tuple[str, str, str], ...] = (
    (CustodyStatus.IN_TRANSIT, "Mark on its way to the vault", "on its way"),
    (CustodyStatus.AT_INTAKE, "Received at intake", "received at intake"),
    (CustodyStatus.IN_VAULT, "Put in the vault", "in the vault"),
    ("verify", "Verified authentic: issue the passport", "verified"),
)
_PATH = (
    CustodyStatus.WITH_OWNER,
    CustodyStatus.IN_TRANSIT,
    CustodyStatus.AT_INTAKE,
    CustodyStatus.IN_VAULT,
)


def _passed(piece: Piece, step: str) -> bool:
    """True when the piece is already at or past this custody step on the way in."""
    if piece.custody_status not in _PATH:
        return False  # with the buyer: the step is refused, with its reason
    return _PATH.index(CustodyStatus(piece.custody_status)) >= _PATH.index(CustodyStatus(step))


def _why_not(piece: Piece) -> str:
    """A refused custody step in plain words, naming the step needed first."""
    return _NEXT_STEP[CustodyStatus(piece.custody_status)]
