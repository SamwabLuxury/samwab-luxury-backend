from django.db.models import QuerySet

from apps.inventory.pieces.enums import MediaKind, VerificationStatus
from apps.inventory.pieces.models import Media


def reference_photos() -> QuerySet[Media]:
    """The reference set (ML handoff step 3): listing photos of verified house pieces
    whose design is known. The photo service builds its reference index from these."""
    return Media.objects.filter(
        kind=MediaKind.LISTING,
        piece__verification_status=VerificationStatus.VERIFIED,
        piece__product_model__isnull=False,
        piece__current_owner__is_house_account=True,
    ).select_related("piece__brand", "piece__product_model", "piece__category")
