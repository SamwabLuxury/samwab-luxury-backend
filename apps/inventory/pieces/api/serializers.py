"""The public view of a piece, as shown inside a listing.

Serial and date codes, costs, owners and staff notes are never returned.
"""

from typing import Any

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inventory.catalog.api.serializers import (
    BrandSerializer,
    CategorySerializer,
    ProductModelSerializer,
)
from apps.inventory.pieces.enums import CustodyStatus, VerificationStatus
from apps.inventory.pieces.lot_record import Row, lot_record
from apps.inventory.pieces.models import Media, Piece
from apps.platform.core.storage import photo_links


class PhotoSizesSerializer(serializers.Serializer[dict[str, str]]):
    """One link per size; each fits a square of that many pixels and is never enlarged."""

    thumb = serializers.URLField(help_text="Up to 400 px: shop cards and lists.")
    medium = serializers.URLField(help_text="Up to 1,200 px: the piece page.")
    zoom = serializers.URLField(help_text='Up to 2,400 px: the "Look closer" viewer.')


class LotRecordRowSerializer(serializers.Serializer[dict[str, str]]):
    # A field called "label" is fine for DRF; its type stubs mistake it for Field.label.
    label = serializers.CharField()  # type: ignore[assignment]
    value = serializers.CharField()


class MediaSerializer(serializers.ModelSerializer[Media]):
    url = serializers.SerializerMethodField(help_text="Full address of the original photo.")
    sizes = serializers.SerializerMethodField(
        help_text="Smaller copies for faster pages. Use these, not url, in the shop."
    )
    alt = serializers.SerializerMethodField(help_text="Text for screen readers.")
    label = serializers.SerializerMethodField(  # type: ignore[assignment]  # as above
        help_text='What the photo shows, for example "Stamp". Null when staff gave none.'
    )
    caption = serializers.SerializerMethodField(
        help_text="One line on what to look for. Null when staff gave none."
    )

    class Meta:
        model = Media
        fields = ("id", "url", "sizes", "kind", "label", "caption", "alt", "sort_order")

    def get_url(self, media: Media) -> str:
        return self._absolute(media.file.url)

    @extend_schema_field(PhotoSizesSerializer)
    def get_sizes(self, media: Media) -> dict[str, str]:
        return {size: self._absolute(link) for size, link in photo_links(media.stored_name).items()}

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_label(self, media: Media) -> str | None:
        return media.label or None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_caption(self, media: Media) -> str | None:
        return media.caption or None

    def _absolute(self, link: str) -> str:
        request = self.context.get("request")
        return request.build_absolute_uri(link) if request else link

    def get_alt(self, media: Media) -> str:
        return f"{media.piece.title}, {media.get_kind_display().lower()} {media.sort_order}"


def vault_location(piece: Piece) -> str | None:
    """ "Vault 1 · shelf 14-B" for a piece in the vault; None anywhere else."""
    if piece.custody_status != CustodyStatus.IN_VAULT:
        return None
    vault = str(settings.VAULT_NAME)
    return f"{vault} \u00b7 shelf {piece.vault_shelf}" if piece.vault_shelf else vault


class PublicPieceSerializer(serializers.ModelSerializer[Piece]):
    brand = BrandSerializer()
    category = CategorySerializer()
    product_model = ProductModelSerializer(allow_null=True)
    media = MediaSerializer(source="photos", many=True)
    lot_record = serializers.SerializerMethodField(
        help_text="The piece's facts as rows to show as they are: maker, model, year, size, "
        "grade, then its attributes."
    )
    passport_code = serializers.SerializerMethodField(
        help_text="Code of its public passport page (GET /api/v1/passports/{code}/); null "
        "until Samwab has verified the piece, or while the passport is hidden."
    )
    passport_number = serializers.SerializerMethodField(
        help_text='The passport number as printed on the card, such as "0042 17"; null as above.'
    )
    item_code = serializers.SerializerMethodField(
        help_text='Samwab\'s item code, shown as "Nº SW-0003"; null when it has none.'
    )
    checked_with = serializers.SerializerMethodField(
        help_text='The service that checked it ("LegitApp"), for "Checked: LegitApp"; null '
        "until the piece is verified, or when Samwab checked it alone."
    )
    check_reference = serializers.SerializerMethodField(
        help_text="That service's reference for the check, such as E-48213; null as above."
    )
    custody_place = serializers.SerializerMethodField(
        help_text='Where it is kept, for "Custody: Illinois, USA"; null unless it is in the vault.'
    )
    vault_location = serializers.SerializerMethodField(
        help_text='The vault and shelf, such as "Vault 1 \u00b7 shelf 14-B" (or "Vault 1" '
        "before a shelf is typed); null unless it is in the vault (build E33)."
    )

    class Meta:
        model = Piece
        fields = (
            "id",
            "title",
            "description",
            "brand",
            "category",
            "product_model",
            "department",
            "size_label",
            "production_year",
            "attributes",
            "condition_grade",
            "verification_status",
            "authentication_basis",
            "custody_status",
            "media",
            "lot_record",
            "passport_code",
            "passport_number",
            "item_code",
            "checked_with",
            "check_reference",
            "custody_place",
            "vault_location",
        )

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_item_code(self, piece: Piece) -> str | None:
        return piece.stock_code or None

    @staticmethod
    def _verified(piece: Piece) -> bool:
        return piece.verification_status == VerificationStatus.VERIFIED

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_checked_with(self, piece: Piece) -> str | None:
        return (piece.checked_with or None) if self._verified(piece) else None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_check_reference(self, piece: Piece) -> str | None:
        if not (self._verified(piece) and piece.checked_with):
            return None
        return piece.check_reference or None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_custody_place(self, piece: Piece) -> str | None:
        if piece.custody_status != CustodyStatus.IN_VAULT:
            return None
        return str(settings.VAULT_PLACE) or None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_vault_location(self, piece: Piece) -> str | None:
        return vault_location(piece)

    @extend_schema_field(LotRecordRowSerializer(many=True))
    def get_lot_record(self, piece: Piece) -> list[Row]:
        return lot_record(piece)

    @staticmethod
    def _passport(piece: Piece) -> Any:
        # Reverse one-to-one: missing until the piece is verified (passports, build 15).
        passport = getattr(piece, "passport", None)
        return passport if passport is not None and passport.is_public else None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_passport_code(self, piece: Piece) -> str | None:
        passport = self._passport(piece)
        return passport.public_code if passport else None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_passport_number(self, piece: Piece) -> str | None:
        passport = self._passport(piece)
        return passport.printed_number if passport else None

    def to_representation(self, instance: Piece) -> dict[str, Any]:
        # Photos are prefetched with their piece; spare a query per photo for the alt text.
        for media in instance.photos.all():
            media.piece = instance
        return super().to_representation(instance)
