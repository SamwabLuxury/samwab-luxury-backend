"""What the seller sends and reads in the sell flow. Never a score, never the serial code."""

from typing import Any

from django.core.files.storage import default_storage
from rest_framework import serializers

from apps.intelligence.ml.enums import RunStatus, RunStep
from apps.intelligence.ml.services import latest_finished
from apps.inventory.catalog import ml_slugs
from apps.inventory.catalog.enums import ConditionGrade
from apps.inventory.catalog.models import Brand, Category, ProductModel
from apps.inventory.submissions import authenticate_first, price_hold, review, services
from apps.inventory.submissions.enums import (
    OPEN_FOR_PHOTOS,
    Completeness,
    QualityStatus,
    SubmissionStatus,
)
from apps.inventory.submissions.models import SellSubmission, SubmissionPhoto
from apps.inventory.submissions.selectors import Slot, slots
from apps.inventory.submissions.wording import more_detail, photo_fix
from apps.platform.core.api.money import MoneySerializer
from apps.shop.pricing.services import seller_price


class NamedSerializer(serializers.Serializer):  # type: ignore[type-arg]
    slug = serializers.CharField()
    name = serializers.CharField()


def _named(entry: Any) -> dict[str, str] | None:
    return None if entry is None else {"slug": entry.slug, "name": entry.name}


class _DesignFields(serializers.Serializer):  # type: ignore[type-arg]
    """``claimed_brand`` and ``claimed_product_model`` as slugs; a design needs its house."""

    claimed_brand = serializers.SlugRelatedField(
        slug_field="slug",
        queryset=Brand.objects.filter(is_active=True),
        required=False,
        allow_null=True,
    )
    claimed_product_model = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, max_length=160
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "claimed_product_model" not in attrs:
            return attrs
        slug = attrs["claimed_product_model"] or ""
        if not slug:
            attrs["claimed_product_model"] = None
            return attrs
        brand = attrs.get("claimed_brand", getattr(self.instance, "claimed_brand", None))
        if brand is None:
            raise serializers.ValidationError(
                {"claimed_brand": "Choose the house before the design."}
            )
        design = ProductModel.objects.filter(brand=brand, slug=slug, is_active=True).first()
        if design is None:
            raise serializers.ValidationError(
                {"claimed_product_model": "We don't know this design for that house."}
            )
        attrs["claimed_product_model"] = design
        return attrs


class SubmissionCreateSerializer(_DesignFields):
    category = serializers.SlugRelatedField(slug_field="slug", queryset=Category.objects.all())


class SubmissionUpdateSerializer(_DesignFields):
    size_label = serializers.CharField(required=False, allow_blank=True, max_length=40)
    colour = serializers.CharField(required=False, allow_blank=True, max_length=60)
    material = serializers.CharField(required=False, allow_blank=True, max_length=80)
    production_year = serializers.IntegerField(
        required=False, allow_null=True, min_value=1837, max_value=2100
    )
    serial_code = serializers.CharField(
        required=False, allow_blank=True, max_length=60, write_only=True
    )
    serial_not_found = serializers.BooleanField(required=False)
    declared_condition = serializers.ChoiceField(
        choices=ConditionGrade.choices, required=False, allow_blank=True
    )
    declared_repairs = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    completeness = serializers.MultipleChoiceField(choices=Completeness.choices, required=False)

    def validate_completeness(self, value: set[str]) -> list[str]:
        return [item for item in Completeness.values if item in value]

    def validate_serial_code(self, value: str) -> str:
        return value.strip()


class SubmissionSerializer(serializers.ModelSerializer):  # type: ignore[type-arg]
    category = serializers.SerializerMethodField()
    claimed_brand = serializers.SerializerMethodField()
    claimed_product_model = serializers.SerializerMethodField()
    confirmed_brand = serializers.SerializerMethodField()
    confirmed_product_model = serializers.SerializerMethodField(
        help_text="The design she confirmed once the check started (E40)."
    )
    has_serial_code = serializers.SerializerMethodField(
        help_text="She gave a date code or serial. The code itself is never sent back."
    )
    can_change = serializers.SerializerMethodField(
        help_text="Photos and details can still change (draft, retake or more photos)."
    )
    listing_held = serializers.SerializerMethodField(
        help_text="Build E78: listed, but we're checking her price before buyers see it "
        "(E77), so the selling desk keeps it under her bags in progress."
    )

    class Meta:
        model = SellSubmission
        fields = (
            "id",
            "status",
            "category",
            "claimed_brand",
            "claimed_product_model",
            "confirmed_brand",
            "confirmed_product_model",
            "size_label",
            "colour",
            "material",
            "production_year",
            "has_serial_code",
            "serial_not_found",
            "declared_condition",
            "declared_repairs",
            "completeness",
            "can_change",
            "listing_held",
            "created_at",
            "submitted_at",
        )

    def get_category(self, submission: SellSubmission) -> dict[str, str] | None:
        return _named(submission.category)

    def get_listing_held(self, submission: SellSubmission) -> bool:
        return price_hold.is_held(submission)

    def get_claimed_brand(self, submission: SellSubmission) -> dict[str, str] | None:
        return _named(submission.claimed_brand)

    def get_claimed_product_model(self, submission: SellSubmission) -> dict[str, str] | None:
        return _named(submission.claimed_product_model)

    def get_confirmed_brand(self, submission: SellSubmission) -> dict[str, str] | None:
        return _named(submission.confirmed_brand)

    def get_confirmed_product_model(self, submission: SellSubmission) -> dict[str, str] | None:
        return _named(submission.confirmed_product_model)

    def get_has_serial_code(self, submission: SellSubmission) -> bool:
        return bool(submission.serial_code)

    def get_can_change(self, submission: SellSubmission) -> bool:
        return submission.status in OPEN_FOR_PHOTOS


def slot_state(slot: Slot, asked_again: bool = False) -> str:
    if slot.photo is None:
        return "missing"
    if asked_again:
        return "retake"
    return {
        QualityStatus.PENDING: "checking",
        QualityStatus.OK: "ok",
        QualityStatus.RETAKE: "retake",
    }[slot.photo.quality_status]  # type: ignore[index]


def photo_body(photo: SubmissionPhoto, slot_name: str, asked_again: bool = False) -> dict[str, Any]:
    retake = photo.quality_status == QualityStatus.RETAKE
    body = {
        "id": str(photo.pk),
        "url": default_storage.url(photo.stored_name),
        "quality_status": photo.quality_status,
        "reason": photo.quality_reason or None,
        "message": photo_fix(photo.quality_reason, slot_name) if retake else None,
        "stamp": photo.stamp or None,
    }
    if asked_again and not retake:
        body["reason"] = "needs_more_evidence"
        body["message"] = more_detail(slot_name)
    return body


def asked_again(submission: SellSubmission) -> set[str]:
    """Slots staff asked for again (build E41) whose photo is older than the request."""
    wanted, asked = review.requested_slots(submission)
    if asked is None:
        return set()
    current = {
        photo.capture_shot.code: photo
        for photo in SubmissionPhoto.objects.select_related("capture_shot").filter(
            submission=submission, is_current=True
        )
    }
    return {code for code in wanted if not review.retaken_since(current.get(code), asked)}


def slot_body(slot: Slot, again: set[str] | None = None) -> dict[str, Any]:
    shot = slot.shot
    asked = shot.code in (again or set())
    return {
        "code": shot.code,
        "name": shot.name,
        "instructions": shot.instructions,
        "is_required": shot.is_required,
        "benefit": None if shot.is_required else (shot.seller_benefit or None),
        "min_long_edge": shot.min_long_edge,
        "state": slot_state(slot, asked),
        "photo": None if slot.photo is None else photo_body(slot.photo, shot.name, asked),
    }


class SlotPhotoSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    url = serializers.CharField()
    quality_status = serializers.ChoiceField(choices=QualityStatus.choices)
    reason = serializers.CharField(allow_null=True, help_text="A QualityReason code.")
    message = serializers.CharField(allow_null=True, help_text="The slot and the fix, in words.")
    stamp = serializers.CharField(
        allow_null=True,
        help_text="Build E54: shown on a live camera photo, such as 7K4Q · 12 DEC 14:07 · "
        "SAMWAB CAMERA (session code, our server's time in Chicago). Null for an upload.",
    )


class SlotSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField()
    name = serializers.CharField()
    instructions = serializers.CharField()
    is_required = serializers.BooleanField()
    benefit = serializers.CharField(
        allow_null=True, help_text="For an optional slot: what it adds."
    )
    min_long_edge = serializers.IntegerField(help_text="Smallest long side, in pixels.")
    state = serializers.ChoiceField(choices=["missing", "checking", "ok", "retake"])
    photo = SlotPhotoSerializer(allow_null=True)


class PhotoUploadSerializer(serializers.Serializer):  # type: ignore[type-arg]
    slot = serializers.CharField(max_length=50, help_text="The slot's code, from /shots/.")
    photo = serializers.FileField(help_text="JPEG, PNG, WebP or HEIC; location data is removed.")


class CandidateSerializer(serializers.Serializer):  # type: ignore[type-arg]
    brand = NamedSerializer()
    product_model = NamedSerializer()


class IdentificationSerializer(serializers.Serializer):  # type: ignore[type-arg]
    candidates = CandidateSerializer(
        many=True, help_text="Best first; at most 3. Empty: no match, she chooses herself."
    )
    claimed_rank = serializers.IntegerField(
        allow_null=True,
        help_text="Where her own choice is in the list (1 = first); null if not in it.",
    )
    suggested_brand = NamedSerializer(
        allow_null=True,
        help_text="E71: the brand to fill in for her, even when no model matched (the "
        "service's decided brand, else the first candidate's); null if neither.",
    )
    confirmed = CandidateSerializer(allow_null=True, help_text="The design she confirmed.")
    needs_confirmation = serializers.BooleanField(
        help_text="Ask her to confirm or correct the design (S8)."
    )
    typed_model = serializers.CharField(
        allow_null=True,
        help_text="E62: the model's name she typed (not in our list), until staff choose it.",
    )


class DesignConfirmSerializer(serializers.Serializer):  # type: ignore[type-arg]
    brand = serializers.SlugRelatedField(
        slug_field="slug", queryset=Brand.objects.filter(is_active=True)
    )
    product_model = serializers.CharField(
        max_length=160, required=False, help_text="A design's slug, from the house's list."
    )
    typed_model = serializers.CharField(
        max_length=120,
        min_length=2,
        required=False,
        help_text="Build E62 (S8): the model's name as she knows it, when it isn't in the "
        "list. Send this or `product_model`, not both. A specialist then reviews the bag.",
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        typed = (attrs.get("typed_model") or "").strip()
        if bool(typed) == bool(attrs.get("product_model")):
            raise serializers.ValidationError(
                {"product_model": "Choose the model from the list, or type its name."}
            )
        if typed:
            return {"brand": attrs["brand"], "typed": typed}
        design = (
            ProductModel.objects.select_related("brand")
            .filter(brand=attrs["brand"], slug=attrs["product_model"], is_active=True)
            .first()
        )
        if design is None:
            raise serializers.ValidationError(
                {"product_model": "We don't know this design for that house."}
            )
        return {"design": design}


class ReasonSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField()
    sentence = serializers.CharField()


class PriceReasonSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(help_text="Such as box.")
    label = serializers.CharField(help_text="Such as Box included.")  # type: ignore[assignment]
    direction = serializers.ChoiceField(choices=("up", "down"))


class MarketAskingSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """eBay's asking-price range now (build E53). Show it with ``label``; never as sales."""

    low = MoneySerializer()
    high = MoneySerializer()
    label = serializers.CharField(  # type: ignore[assignment]
        help_text="Such as Listed on eBay now (asking prices, not sales)."
    )


class PriceSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """The price screen (S11): a suggestion only; she sets any asking price."""

    status = serializers.ChoiceField(
        choices=("ready", "pending", "specialist"),
        help_text="pending: being worked out (a minute or two; read again). specialist: a "
        "pricing specialist sets the range (too few sales, or prices disagree); see message.",
    )
    set_by = serializers.ChoiceField(
        choices=("recent_sales", "market_asking", "price_model", "specialist"),
        allow_null=True,
        help_text="recent_sales: our past sales. market_asking: what sellers ask on eBay now "
        "(asking prices, not sales). price_model: the photo service's pricing model. "
        "specialist: set by our pricing specialist.",
    )
    low = MoneySerializer(allow_null=True)
    typical = MoneySerializer(allow_null=True)
    high = MoneySerializer(allow_null=True)
    message = serializers.CharField()
    reasons = PriceReasonSerializer(many=True)
    market_asking = MarketAskingSerializer(allow_null=True)


class PayoutPreviewSerializer(serializers.Serializer):  # type: ignore[type-arg]
    price = MoneySerializer()
    fee_bps = serializers.IntegerField(help_text="Samwab's fee in basis points: 2500 = 25%.")
    fee = MoneySerializer()
    you_receive = MoneySerializer()


class OutcomeSerializer(serializers.Serializer):  # type: ignore[type-arg]
    decision = serializers.ChoiceField(
        choices=["accepted", "in_review", "more_photos_needed", "declined"]
    )
    message = serializers.CharField(help_text="The story in words (S10).")
    reasons = ReasonSerializer(many=True)
    confidence_label = serializers.CharField(
        allow_null=True, help_text='Such as "Strong match"; never the score.'
    )
    requested_slots = serializers.ListField(
        child=serializers.CharField(), help_text="Slots to photograph again."
    )
    answer_within_minutes = serializers.IntegerField(
        allow_null=True, help_text="While in review: when staff answer."
    )


class FirstCheckSerializer(serializers.Serializer):  # type: ignore[type-arg]
    status = serializers.ChoiceField(choices=("requested", "with_legitapp", "passed", "failed"))
    message = serializers.CharField()
    reference = serializers.CharField(
        allow_null=True, help_text="LegitApp's case ID, once decided."
    )


class AuthenticationSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """How her bag is authenticated (build E55; S10.5, S12, S15)."""

    required = serializers.BooleanField(  # type: ignore[assignment]  # a field named like Field.required
        help_text="It must pass LegitApp before it is listed (S10.5)."
    )
    why = serializers.CharField(allow_null=True, help_text="S10.5's Why, when required.")
    offered = serializers.BooleanField(
        help_text="She may choose authenticate first (S12); false: not available for this model."
    )
    route = serializers.ChoiceField(
        choices=("", "authenticate_first", "before_shipping"),
        help_text="Her choice (S12); empty until she chooses.",
    )
    first_check = FirstCheckSerializer(
        allow_null=True,
        help_text="LegitApp's check, once asked for: before listing, or after it with "
        "Authenticate now (E64).",
    )
    can_authenticate_now = serializers.BooleanField(
        help_text="Build E64 (S15): her live bag, listed without LegitApp, may be sent now "
        "(POST `/authenticate-now/`)."
    )


class AuthenticationRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    route = serializers.ChoiceField(choices=("authenticate_first", "before_shipping"))


class StatusSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=SubmissionStatus.choices)
    slots = SlotSerializer(many=True)
    missing_slots = serializers.ListField(
        child=serializers.CharField(),
        help_text="Required slots with no photo, or whose photo needs a retake.",
    )
    ready_to_check = serializers.BooleanField()
    identification = IdentificationSerializer(
        allow_null=True, help_text="The bag the photos look like, once the check has started."
    )
    outcome = OutcomeSerializer(
        allow_null=True, help_text="The check's result (build E41); null while it runs."
    )
    authentication = AuthenticationSerializer(
        allow_null=True, help_text="Build E55: null before the bag is accepted."
    )
    price = PriceSerializer(
        allow_null=True,
        help_text="The price range once the bag is accepted (build E42); null before.",
    )
    listing_id = serializers.UUIDField(
        allow_null=True, help_text="Her live listing once she has listed the bag (E43)."
    )
    listing_held = serializers.BooleanField(
        help_text="Build E77: she listed it but we're checking her price before buyers see "
        "it; show `listing_held_message` instead of “live”, and don't link to the listing."
    )
    listing_held_message = serializers.CharField(allow_null=True)


class AgreementPointSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField()
    text = serializers.CharField()


class ListRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """S14: her price, the lowest she'd accept, and the signed agreement."""

    ask_minor = serializers.IntegerField(
        min_value=100, max_value=100_000_000, help_text="Her asking price in US cents."
    )
    floor_minor = serializers.IntegerField(
        min_value=100,
        max_value=100_000_000,
        required=False,
        allow_null=True,
        help_text="The lowest price she'd accept (for offers, later); optional.",
    )
    agreement_version = serializers.CharField(
        max_length=20, help_text="The consignment agreement version in force she read."
    )
    signed_name = serializers.CharField(max_length=200, help_text="Her full name, typed.")
    agreed = serializers.ListField(
        child=serializers.CharField(max_length=40),
        max_length=10,
        help_text="The agreement point codes she ticked: all five are needed.",
    )
    takes_offers = serializers.BooleanField(
        default=True,
        help_text='S11 "Let buyers make offers" (E62): false = buy at her price only.',
    )


def _suggested_brand(answer: dict[str, Any], found: list[dict[str, Any]]) -> Any:
    """Build E71: the brand the service settled on (``brand_suggestion.decided_brand``),
    to fill her Brand box even when no model matched; else the top candidate's brand.
    How it decided (``decided_by``, second opinions) stays with staff."""
    suggestion = answer.get("brand_suggestion")
    decided = suggestion.get("decided_brand") if isinstance(suggestion, dict) else None
    if isinstance(decided, dict):
        decided = decided.get("slug")
    brand = ml_slugs.brand_for(decided) if isinstance(decided, str) else None
    if brand is not None and brand.is_active:
        return _named(brand)
    return found[0]["brand"] if found else None


def identification(submission: SellSubmission) -> dict[str, Any] | None:
    """Null until the bag has been identified; after a failed run, no candidates."""
    run = latest_finished(submission, RunStep.IDENTIFY)
    if run is None:
        return None
    confirmed = submission.confirmed_product_model
    answer = (run.response or {}) if run.status == RunStatus.DONE else {}
    found = []
    for candidate in answer.get("candidates", [])[:3]:
        if not isinstance(candidate, dict):
            continue
        design = (
            ProductModel.objects.select_related("brand")
            .filter(
                brand__slug=ml_slugs.ours(candidate.get("brand")),
                slug=candidate.get("product_model"),
                is_active=True,
            )
            .first()
        )
        if design is not None:
            found.append({"brand": _named(design.brand), "product_model": _named(design)})
    rank = answer.get("claimed_rank")
    return {
        "candidates": found,
        "suggested_brand": _suggested_brand(answer, found),
        "claimed_rank": rank if isinstance(rank, int) else None,
        "confirmed": None
        if confirmed is None
        else {"brand": _named(confirmed.brand), "product_model": _named(confirmed)},
        "needs_confirmation": confirmed is None
        and not submission.typed_model_name
        and submission.status == SubmissionStatus.CHECKING,
        "typed_model": submission.typed_model_name or None,
    }


def status_body(submission: SellSubmission) -> dict[str, Any]:
    found = slots(submission)
    again = asked_again(submission)
    states = {slot.shot.code: slot_state(slot, slot.shot.code in again) for slot in found}
    missing = [
        slot.shot.code
        for slot in found
        if (services.needs_photo(submission, slot.shot) or slot.shot.code in again)
        and states[slot.shot.code] in ("missing", "retake")
    ]
    # Build E54c: a retake on an optional photo doesn't hold her up (the bag goes to the
    # check without it); a needed one is already in ``missing``.
    checking = any(state == "checking" for state in states.values())
    held = price_hold.is_held(submission)  # build E77
    return {
        "id": submission.pk,
        "status": submission.status,
        "slots": [slot_body(slot, again) for slot in found],
        "missing_slots": missing,
        "ready_to_check": submission.status in OPEN_FOR_PHOTOS and not missing and not checking,
        "identification": identification(submission),
        "outcome": review.outcome(submission),
        "authentication": authenticate_first.body(submission),
        "price": seller_price(submission),
        "listing_id": submission.listing_id,
        "listing_held": held,
        "listing_held_message": price_hold.SELLER_MESSAGE if held else None,
    }
