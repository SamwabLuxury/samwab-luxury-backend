"""The seller's sell flow, up to the check: ``/api/v1/sell/submissions/`` (build E38).

Signed in, with a verified email to start a draft. A seller sees only her own
submissions (another seller's is 404). Never a score, never the serial code.
"""

from typing import Any

from django.conf import settings
from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.generics import ListAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.pieces.photos import prepare
from apps.inventory.submissions import selectors, services
from apps.inventory.submissions.api.serializers import (
    AgreementPointSerializer,
    AuthenticationRequestSerializer,
    DesignConfirmSerializer,
    ListRequestSerializer,
    PayoutPreviewSerializer,
    PhotoUploadSerializer,
    SlotSerializer,
    StatusSerializer,
    SubmissionCreateSerializer,
    SubmissionSerializer,
    SubmissionUpdateSerializer,
    asked_again,
    photo_body,
    slot_body,
    status_body,
)
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.exceptions import (
    LiveCameraOnlyError,
    PriceNotReadyError,
    PriceNotValidError,
)
from apps.inventory.submissions.models import SellSubmission
from apps.platform.core.client_ip import get_client_ip
from apps.platform.core.exceptions import NotFoundError
from apps.platform.idempotency.api import idempotent
from apps.shop.pricing.services import payout_preview
from apps.users.accounts.models import User

TAG = ["Selling"]


def _user(request: Request) -> User:
    return request.user  # type: ignore[return-value]


def _mine(request: Request, submission_id: str) -> SellSubmission:
    found = selectors.submission_for(_user(request), submission_id)
    if found is None:
        raise NotFoundError()
    return found


class WakeView(APIView):
    """Build E71 (the ML team): the photo service sleeps when nobody sells and takes about
    75 seconds to start. Opening the sell flow starts it, so it's up by her first photo.

    Never waits: the ping runs in the background, at most once a minute per server process.
    Open to anyone (the sell pages are), and it tells nothing back.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_scope = "wake"  # build E74

    @extend_schema(
        summary="Wake the photo service before a seller's first photo",
        request=None,
        responses={204: OpenApiResponse(description="Asked; nothing to wait for.")},
        auth=[],
    )
    def post(self, request: Request) -> Response:
        from apps.intelligence.ml import client

        client.wake()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SubmissionListView(ListAPIView):  # type: ignore[type-arg]
    change_throttle_scope = "sell_start"  # build E80
    serializer_class = SubmissionSerializer

    def get_queryset(self) -> QuerySet[SellSubmission]:
        return selectors.submissions_of(_user(self.request))

    @extend_schema(summary="My sell submissions", operation_id="sell_list", tags=TAG)
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        summary="Start selling a bag",
        description="Starts a draft for a category (bags only for now), with the house and "
        "design if she knows them (slugs; a design needs its house). Her photo slots come "
        "from the capture protocol in force (the design's own, else the category's). 422 "
        "`email_not_verified`; 422 `category_not_offered` for a category we don't take yet; "
        "422 `design_not_in_category`. Needs an `Idempotency-Key`.",
        operation_id="sell_create",
        tags=TAG,
        request=SubmissionCreateSerializer,
        responses={201: SubmissionSerializer},
    )
    @idempotent
    def post(self, request: Request) -> Response:
        incoming = SubmissionCreateSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        submission = services.start_submission(_user(request), **incoming.validated_data)
        return Response(SubmissionSerializer(submission).data, status=status.HTTP_201_CREATED)


class SubmissionDetailView(APIView):
    @extend_schema(
        summary="Get one of my sell submissions",
        operation_id="sell_get",
        tags=TAG,
        responses=SubmissionSerializer,
    )
    def get(self, request: Request, id: str) -> Response:
        return Response(SubmissionSerializer(_mine(request, id)).data)

    @extend_schema(
        summary="Change my bag's details",
        description="Size, colour, material, year, date code (or none found), condition, "
        "repairs, what comes with it, and the house and design. Only while photos can "
        "change (`can_change`); otherwise 409 `submission_locked`. The date code is kept "
        "encrypted and never sent back (`has_serial_code`).",
        operation_id="sell_update",
        tags=TAG,
        request=SubmissionUpdateSerializer,
        responses=SubmissionSerializer,
    )
    def patch(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        incoming = SubmissionUpdateSerializer(submission, data=request.data, partial=True)
        incoming.is_valid(raise_exception=True)
        submission = services.update_details(
            submission, by=_user(request), **incoming.validated_data
        )
        return Response(SubmissionSerializer(submission).data)


class ShotsView(APIView):
    @extend_schema(
        summary="My bag's photo slots",
        description="The slots to photograph, in order: required or optional (with what an "
        "optional one adds), the smallest long side in pixels, and each slot's state "
        "(`missing`, `checking`, `ok`, `retake` with the reason and the fix in words).",
        operation_id="sell_shots",
        tags=TAG,
        responses=SlotSerializer(many=True),
    )
    def get(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        again = asked_again(submission)
        return Response([slot_body(slot, again) for slot in selectors.slots(submission)])


class PhotoUploadView(APIView):
    change_throttle_scope = "sell_photos"  # build E80
    parser_classes = (MultiPartParser, FormParser)

    @extend_schema(
        summary="Upload one photo for one slot",
        description="Multipart: `slot` (its code) and `photo` (JPEG, PNG, WebP or HEIC; HEIC "
        "is kept as a JPEG; location data is removed). Replaces the slot's earlier photo "
        "and starts its quality check (`quality_status: pending`; read the result from "
        "/status/ or /shots/). 422 `photo_rejected`, 422 `photo_too_small` (under the "
        "slot's `min_long_edge`), 422 `unknown_slot`, 409 `submission_locked`. With live "
        "photos only switched on (build E54), 409 `live_camera_only`: use the camera session.",
        operation_id="sell_photo_upload",
        tags=TAG,
        request={"multipart/form-data": PhotoUploadSerializer},
        responses={201: SlotSerializer},
    )
    def post(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        if settings.SELL_LIVE_CAMERA_ONLY:
            raise LiveCameraOnlyError()  # build E54: photos come from the live camera
        incoming = PhotoUploadSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        prepared = prepare(incoming.validated_data["photo"])
        row = services.add_photo(
            submission, slot=incoming.validated_data["slot"], photo=prepared, by=_user(request)
        )
        shot = row.capture_shot
        body = {**slot_body(selectors.Slot(shot, row)), "photo": photo_body(row, shot.name)}
        return Response(body, status=status.HTTP_201_CREATED)


class CheckView(APIView):
    @extend_schema(
        summary="Ask for my bag's check",
        description="Once every required slot has a photo that passed. 422 "
        "`required_shots_missing` names each slot in `errors` (missing, or its retake "
        "reason with the fix); 409 `photos_still_checking` while a photo is being checked. "
        "Then `status` is `checking` and the bag is identified from its photos (read it in "
        "/status/). Asking again while checking changes nothing.",
        operation_id="sell_check",
        tags=TAG,
        request=None,
        responses={200: SubmissionSerializer, 422: OpenApiResponse(description="Not ready")},
    )
    def post(self, request: Request, id: str) -> Response:
        submission = services.ask_for_check(_mine(request, id), by=_user(request))
        return Response(SubmissionSerializer(submission).data)


class StatusView(APIView):
    @extend_schema(
        summary="Everything my sell screen needs",
        description="The status, every slot with its photo result, the required slots still "
        "missing or to retake, whether the check can start, and once it has started the "
        "bag the photos look like (`identification`), the check's `outcome` (E41) and, "
        "once accepted, the suggested `price` range with its reasons (E42; `status` "
        "`specialist` when too few recent sales). Never a score or the past sales.",
        operation_id="sell_status",
        tags=TAG,
        responses=StatusSerializer,
    )
    def get(self, request: Request, id: str) -> Response:
        return Response(StatusSerializer(status_body(_mine(request, id))).data)


class IdentificationView(APIView):
    @extend_schema(
        summary="Confirm or correct my bag's design",
        description="Once the check has started: `brand` and `product_model` (slugs), "
        "usually one of the suggestions in /status/ `identification`, or any design of her "
        "category when none fits. The check compares her photos with the design she "
        "confirms. Or (E62) `brand` and `typed_model`, the model's name when it isn't in the "
        "list: the bag goes to a specialist (`in_review`), who chooses the design. 409 "
        "`submission_locked` outside the check; 422 `design_not_in_category`. Answers like "
        "/status/.",
        operation_id="sell_identification",
        tags=TAG,
        request=DesignConfirmSerializer,
        responses=StatusSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        incoming = DesignConfirmSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        chosen = incoming.validated_data
        if "typed" in chosen:  # build E62: not in our list; a specialist reviews it
            submission = services.name_design(
                submission, brand=chosen["brand"], typed=chosen["typed"], by=_user(request)
            )
        else:
            submission = services.confirm_design(
                submission, design=chosen["design"], by=_user(request)
            )
        return Response(StatusSerializer(status_body(submission)).data)


MAX_PRICE_MINOR = 100_000_000  # $1,000,000


class PayoutPreviewView(APIView):
    @extend_schema(
        summary="What I receive at my price",
        description="Once the bag has passed the check: Samwab's fee and what she receives "
        "at `price_minor` (US cents), worked out on the server for the line under her "
        "price. 409 `price_not_ready` before acceptance; 422 `price_not_valid`.",
        operation_id="sell_payout_preview",
        tags=TAG,
        parameters=[OpenApiParameter("price_minor", int, required=True, description="US cents.")],
        responses=PayoutPreviewSerializer,
    )
    def get(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        if submission.status not in (SubmissionStatus.ACCEPTED, SubmissionStatus.LISTED):
            raise PriceNotReadyError()
        raw = request.query_params.get("price_minor", "")
        if not raw.isdigit() or not 100 <= int(raw) <= MAX_PRICE_MINOR:
            raise PriceNotValidError()
        return Response(PayoutPreviewSerializer(payout_preview(int(raw))).data)


class AgreementPointsView(APIView):
    @extend_schema(
        summary="The agreement's tick boxes",
        description="S14: one tick box each, in order. Send every `code` back in `agreed` "
        "when listing. The agreement itself is the `consignment_agreement` legal text in "
        "force.",
        operation_id="sell_agreement_points",
        tags=TAG,
        responses=AgreementPointSerializer(many=True),
    )
    def get(self, request: Request) -> Response:
        from apps.inventory.submissions.going_live import agreement_points

        return Response(AgreementPointSerializer(agreement_points(), many=True).data)


class AuthenticationView(APIView):
    @extend_schema(
        summary="Choose how my bag is authenticated",
        description="S12, once accepted: `authenticate_first` (LegitApp checks it from photos "
        "before it goes live; buyers see “Authenticated by LegitApp”) or `before_shipping` "
        "(list now; authenticated before it reaches the buyer). Answers like `/status/`. 409 "
        "`authenticate_first_required` (S10.5: this bag must be authenticated first), "
        "`authenticate_first_unavailable` (not for this model yet), "
        "`authentication_route_locked` (already with LegitApp), `not_ready_to_list`.",
        operation_id="sell_authentication",
        tags=TAG,
        request=AuthenticationRequestSerializer,
        responses=StatusSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        from apps.inventory.submissions import authenticate_first

        submission = _mine(request, id)
        body = AuthenticationRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        found = authenticate_first.choose(
            submission, route=body.validated_data["route"], by=_user(request)
        )
        return Response(StatusSerializer(status_body(found)).data)


class AuthenticateNowView(APIView):
    @extend_schema(
        summary="Authenticate my live bag now",
        description="Build E64 (S15): her bag is on sale, listed to be authenticated before "
        "shipping; she asks for LegitApp now (`authentication.can_authenticate_now`). Staff "
        "send its photos; it stays on sale. A pass shows “Authenticated by LegitApp” on her "
        "listing; a fail takes it off sale. Answers like `/status/`. 409 "
        "`authenticate_now_unavailable`.",
        operation_id="sell_authenticate_now",
        tags=TAG,
        request=None,
        responses=StatusSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        from apps.inventory.submissions import authenticate_first

        found = authenticate_first.authenticate_now(_mine(request, id), by=_user(request))
        return Response(StatusSerializer(status_body(found)).data)


class ListView(APIView):
    @extend_schema(
        summary="List my bag",
        description="Once the bag has passed our check (`accepted`): her asking price, an "
        "optional lowest price, every agreement point ticked and the consignment agreement "
        "signed with her typed name. The bag goes live, shipped from her home, marked "
        "`authenticated_before_it_ships`, or `authenticated_by_legitapp` when it passed "
        "LegitApp first (build E55); the answer is like `/status/` with `listing_id`. Build "
        "E77: a price under 60% of the low end of our range is listed but waits for staff; "
        "the answer then has `listing_held` true. 409 "
        "`authentication_first_pending` (it must pass LegitApp first), `not_ready_to_list`; "
        "422 `floor_above_ask`, `agreement_points_missing` (per point "
        "in `errors`), `signed_name_required`; 409 `legal_document_not_current` when the "
        "version isn't the one in force. Idempotency-Key required.",
        operation_id="sell_list_bag",
        tags=TAG,
        request=ListRequestSerializer,
        responses=StatusSerializer,
    )
    @idempotent
    def post(self, request: Request, id: str) -> Response:
        from apps.inventory.submissions.going_live import list_submission

        submission = _mine(request, id)
        body = ListRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        list_submission(
            submission,
            ask_minor=data["ask_minor"],
            floor_minor=data.get("floor_minor"),
            agreement_version=data["agreement_version"],
            signed_name=data["signed_name"],
            agreed=data["agreed"],
            ip_address=get_client_ip(),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            takes_offers=data["takes_offers"],
        )
        submission.refresh_from_db()
        return Response(StatusSerializer(status_body(submission)).data)
