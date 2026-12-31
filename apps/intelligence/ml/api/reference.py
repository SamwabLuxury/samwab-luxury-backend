"""The reference set for the photo service: ``GET /internal/ml/reference-photos/`` (E40).

The service calls it to build its reference index (which designs look like what).
Signed like everything between us: ``X-Samwab-Signature: sha256=<HMAC-SHA256 of the
request's path and query>``, such as ``/internal/ml/reference-photos/?cursor=…``,
with the shared secret. Unsigned or wrongly signed: 404, like any unknown address.
Not in the API description: the web app never calls it.
"""

from typing import Any

from django.core.files.storage import default_storage
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.intelligence.ml import client, selectors
from apps.inventory.catalog import ml_slugs
from apps.inventory.pieces.models import Media
from apps.platform.core.api.pagination import CursorPagination
from apps.platform.core.exceptions import NotFoundError


class ReferencePaging(CursorPagination):
    page_size = 100


def _row(photo: Media) -> dict[str, Any]:
    piece = photo.piece
    design = piece.product_model
    return {
        "photo_id": str(photo.pk),
        "url": default_storage.url(photo.stored_name),
        "sha256": photo.sha256,
        "piece_id": str(piece.pk),
        "category": piece.category.slug,
        "brand": ml_slugs.theirs(piece.brand),  # E71: the service's slug (dior)
        "product_model": design.slug if design else None,
        "label": photo.label or None,
        "updated_at": photo.updated_at.isoformat(),
    }


@extend_schema(exclude=True)
class ReferencePhotosView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request: Request) -> Response:
        signed = request._request.get_full_path().encode()
        if not client.signature_is_valid(signed, request.headers.get(client.SIGNATURE_HEADER)):
            raise NotFoundError()
        paging = ReferencePaging()
        page = paging.paginate_queryset(selectors.reference_photos(), request, view=self)
        return paging.get_paginated_response([_row(photo) for photo in page or []])
