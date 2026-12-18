"""The live Samwab camera's endpoints (build E54). See ``submissions/camera.py``.

On her computer (signed in, her own bag):

* ``POST /sell/submissions/{id}/camera/``: start a session (S3.2: the QR code).
* ``GET  /sell/submissions/{id}/camera/``: the monitor (S4.1 connected, S4.2 asleep).
* ``POST /sell/submissions/{id}/camera/end/``: "End the session".

On her phone (no sign-in: the pairing token, then the phone's own camera key in the
``X-Camera-Key`` header):

* ``POST /sell/camera/pair/``: the QR link's token → the camera key, once.
* ``GET  /sell/camera/``: what to shoot next, the random check when due (read every few
  seconds: it also keeps the session "connected").
* ``POST /sell/camera/photos/``: a live photo for one slot.
* ``POST /sell/camera/checks/``: the photo for the random check on her screen.
"""

from typing import Any

from django.core.files.storage import default_storage
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.pieces.photos import prepare
from apps.inventory.submissions import camera, selectors
from apps.inventory.submissions.api.serializers import (
    PhotoUploadSerializer,
    SlotSerializer,
    asked_again,
    photo_body,
    slot_body,
)
from apps.inventory.submissions.api.views import TAG, _mine, _user
from apps.inventory.submissions.enums import PoseCheckStatus
from apps.inventory.submissions.models import CaptureSession, SellSubmission

KEY_HEADER = "X-Camera-Key"
KEY = OpenApiParameter(
    KEY_HEADER,
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="This phone's camera key, from /sell/camera/pair/.",
)


# ---------- schema ----------


class PoseCheckSerializer(serializers.Serializer):  # type: ignore[type-arg]
    number = serializers.IntegerField(help_text="1 or 2.")
    status = serializers.ChoiceField(choices=PoseCheckStatus.choices)
    prompt = serializers.CharField(
        allow_null=True, help_text="Never on her computer: the pose is a surprise."
    )


class LatestPhotoSerializer(serializers.Serializer):  # type: ignore[type-arg]
    slot = serializers.CharField()
    name = serializers.CharField()
    url = serializers.CharField()
    stamp = serializers.CharField()


class MonitorSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """Her computer while she shoots on her phone (S3.2, S4.1, S4.2)."""

    state = serializers.ChoiceField(
        choices=camera.STATES,
        help_text="waiting: no phone yet (show the QR code). asleep: the phone stopped "
        "asking (her photos stay until the session ends).",
    )
    code = serializers.CharField(allow_null=True)
    device = serializers.CharField(allow_null=True, help_text="Such as iPhone.")
    expires_at = serializers.DateTimeField(allow_null=True)
    seconds_left = serializers.IntegerField()
    photos_taken = serializers.IntegerField()
    slots_done = serializers.IntegerField(help_text="Slots with a current photo.")
    slots_total = serializers.IntegerField()
    latest = LatestPhotoSerializer(allow_null=True)
    checks = PoseCheckSerializer(many=True)


class StartedSerializer(MonitorSerializer):
    pair_url = serializers.CharField(help_text="The QR code's link (30 minutes, one phone).")
    pair_token = serializers.CharField(
        help_text="The same token, for starting the camera on this device."
    )


class PairSerializer(serializers.Serializer):  # type: ignore[type-arg]
    token = serializers.CharField(max_length=100)


class PhoneCheckSerializer(serializers.Serializer):  # type: ignore[type-arg]
    number = serializers.IntegerField()
    prompt = serializers.CharField()
    seconds = serializers.IntegerField(help_text="Her countdown (8).")
    asked_at = serializers.DateTimeField()


class PhoneSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """Her phone's camera screen (S4 mobile)."""

    code = serializers.CharField()
    expires_at = serializers.DateTimeField()
    seconds_left = serializers.IntegerField()
    submission_id = serializers.UUIDField()
    first_slot = serializers.CharField(help_text="The code photo's slot (taken first).")
    code_photo_taken = serializers.BooleanField()
    photos_taken = serializers.IntegerField()
    check = PhoneCheckSerializer(
        allow_null=True, help_text="A random check to take now, before any other photo."
    )
    slots = SlotSerializer(many=True)


class PairedSerializer(PhoneSerializer):
    camera_key = serializers.CharField(help_text=f"Send it as {KEY_HEADER} from now on.")


class CheckPhotoSerializer(serializers.Serializer):  # type: ignore[type-arg]
    photo = serializers.FileField()


# ---------- bodies ----------


def monitor_body(submission: SellSubmission, session: CaptureSession | None) -> dict[str, Any]:
    slots = selectors.slots(submission)
    latest = None
    if session is not None:
        photo = session.photos.select_related("capture_shot").order_by("-created_at").first()
        if photo is not None:
            latest = {
                "slot": photo.capture_shot.code,
                "name": photo.capture_shot.name,
                "url": default_storage.url(photo.stored_name),
                "stamp": photo.stamp,
            }
    return {
        "state": camera.state(session),
        "code": session.code if session else None,
        "device": (session.device_label or None) if session else None,
        "expires_at": session.expires_at if session else None,
        "seconds_left": camera.seconds_left(session) if session else 0,
        "photos_taken": session.photos_taken if session else 0,
        "slots_done": sum(1 for slot in slots if slot.photo is not None),
        "slots_total": len(slots),
        "latest": latest,
        "checks": [
            {"number": check.number, "status": check.status, "prompt": None}
            for check in (session.pose_checks.all() if session else [])
        ],
    }


def phone_body(view: camera.PhoneView) -> dict[str, Any]:
    session = view.session
    submission = session.submission
    again = asked_again(submission)
    check = view.pose_check
    return {
        "code": session.code,
        "expires_at": session.expires_at,
        "seconds_left": camera.seconds_left(session),
        "submission_id": str(submission.pk),
        "first_slot": view.code_photo_slot,
        "code_photo_taken": session.code_photo_id is not None,
        "photos_taken": session.photos_taken,
        "check": None
        if check is None or check.asked_at is None
        else {
            "number": check.number,
            "prompt": check.prompt,
            "seconds": camera.POSE_SECONDS,
            "asked_at": check.asked_at,
        },
        "slots": [slot_body(slot, again) for slot in selectors.slots(submission)],
    }


def _key(request: Request) -> str:
    return str(request.headers.get(KEY_HEADER, ""))


# ---------- on her computer ----------


class CameraView(APIView):
    @extend_schema(
        summary="My bag's camera session",
        description="The monitor while she shoots on her phone (read it every few seconds): "
        "the state (`none`, `waiting` for the phone, `connected`, `asleep`, `ended`, "
        "`expired`), the session code, time left, photos taken, the latest photo with its "
        "stamp, and the random checks' progress (never their poses).",
        operation_id="sell_camera",
        tags=TAG,
        responses=MonitorSerializer,
    )
    def get(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        return Response(monitor_body(submission, camera.current(submission)))

    @extend_schema(
        summary="Start a camera session",
        description="30 minutes, one phone. Ends any open session (its photos stay). Answers "
        "the monitor plus `pair_url` for the QR code and `pair_token` (to use this device "
        "as the camera). Shown once. 409 `submission_locked` once the check has started.",
        operation_id="sell_camera_start",
        tags=TAG,
        request=None,
        responses={201: StartedSerializer},
    )
    def post(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        session, token = camera.start(submission, by=_user(request))
        body = {
            **monitor_body(submission, session),
            "pair_url": camera.pair_url(token),
            "pair_token": token,
        }
        return Response(body, status=status.HTTP_201_CREATED)


class CameraReconnectView(APIView):
    @extend_schema(
        summary="Reconnect a phone to my open camera session",
        description="Build E54b. A new `pair_url` and `pair_token` for the open session, for "
        "when her phone went to sleep, closed the page or she wants another phone. The code, "
        "time left, photos and random checks stay. The phone that was the camera stops being "
        "it (403 `camera_key_invalid`). Answers the monitor (state `waiting`). 409 "
        "`camera_session_not_open` when no session is open; 409 `submission_locked` once the "
        "check has started.",
        operation_id="sell_camera_reconnect",
        tags=TAG,
        request=None,
        responses=StartedSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        session, token = camera.reconnect(submission, by=_user(request))
        return Response(
            {
                **monitor_body(submission, session),
                "pair_url": camera.pair_url(token),
                "pair_token": token,
            }
        )


class CameraEndView(APIView):
    @extend_schema(
        summary="End my camera session",
        description="Her phone stops being the camera. Photos taken stay. Answers the monitor.",
        operation_id="sell_camera_end",
        tags=TAG,
        request=None,
        responses=MonitorSerializer,
    )
    def post(self, request: Request, id: str) -> Response:
        submission = _mine(request, id)
        return Response(monitor_body(submission, camera.end(submission, by=_user(request))))


# ---------- on her phone ----------


class PhoneAPIView(APIView):
    """No sign-in, no session cookie: the token or the camera key is the permission."""

    authentication_classes = ()
    permission_classes = (AllowAny,)


class CameraPairView(PhoneAPIView):
    @extend_schema(
        summary="Make this phone the camera",
        description="The token from the QR link, once. Answers the phone's screen and its "
        f"`camera_key` (send it as `{KEY_HEADER}`). 404 `camera_link_invalid`; 409 "
        "`camera_already_paired` (another phone took it); 410 `camera_session_over`.",
        operation_id="sell_camera_pair",
        tags=TAG,
        request=PairSerializer,
        responses=PairedSerializer,
    )
    def post(self, request: Request) -> Response:
        incoming = PairSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        _, key = camera.pair(
            incoming.validated_data["token"], device=request.headers.get("User-Agent", "")
        )
        return Response({**phone_body(camera.phone_view(key)), "camera_key": key})


class PhoneView(PhoneAPIView):
    @extend_schema(
        summary="This phone's camera session",
        description="Read it every few seconds while shooting: it keeps the session "
        "`connected` on her computer. `check` is a random check to take now (its countdown "
        "starts when it first appears). 403 `camera_key_invalid`; 410 `camera_session_over`.",
        operation_id="sell_camera_phone",
        tags=TAG,
        parameters=[KEY],
        responses=PhoneSerializer,
    )
    def get(self, request: Request) -> Response:
        return Response(phone_body(camera.phone_view(_key(request))))


class PhonePhotoView(PhoneAPIView):
    parser_classes = (MultiPartParser, FormParser)

    @extend_schema(
        summary="A live photo for one slot",
        description="Multipart `slot` and `photo`, from the live camera. The first photo in "
        "a session is the first slot, with the session code on paper (409 "
        "`code_photo_first`); a due random check comes first (409 `pose_check_due`). Then "
        "as an upload: 422 `photo_rejected`, `photo_too_small`, `unknown_slot`; 409 "
        "`submission_locked`. Answers the slot, its photo with the stamp.",
        operation_id="sell_camera_photo",
        tags=TAG,
        parameters=[KEY],
        request={"multipart/form-data": PhotoUploadSerializer},
        responses={201: SlotSerializer},
    )
    def post(self, request: Request) -> Response:
        incoming = PhotoUploadSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        row = camera.take_photo(
            _key(request),
            slot=incoming.validated_data["slot"],
            photo=prepare(incoming.validated_data["photo"]),
        )
        shot = row.capture_shot
        body = {**slot_body(selectors.Slot(shot, row)), "photo": photo_body(row, shot.name)}
        return Response(body, status=status.HTTP_201_CREATED)


class PhoneCheckView(PhoneAPIView):
    parser_classes = (MultiPartParser, FormParser)

    @extend_schema(
        summary="The photo for the random check",
        description="Multipart `photo`, while the check is on her screen. 409 "
        "`pose_check_not_asked`; 409 `pose_check_missed` when too late (a new pose is asked; "
        "read the session again). Answers the phone's screen.",
        operation_id="sell_camera_check",
        tags=TAG,
        parameters=[KEY],
        request={"multipart/form-data": CheckPhotoSerializer},
        responses={201: PhoneSerializer},
    )
    def post(self, request: Request) -> Response:
        incoming = CheckPhotoSerializer(data=request.data)
        incoming.is_valid(raise_exception=True)
        camera.take_pose(_key(request), photo=prepare(incoming.validated_data["photo"]))
        return Response(
            phone_body(camera.phone_view(_key(request))), status=status.HTTP_201_CREATED
        )
