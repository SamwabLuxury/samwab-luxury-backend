"""The live Samwab camera (build E54; the Figma's S3.1-S4.4, agreed on a call 14 Dec).

Her photos are taken live in the browser on her phone, not uploaded:

* **A session** (30 minutes, for one bag). She starts it on her computer, which shows a
  QR code, or on her phone. The pairing link's one-time token gives the phone that
  opens it its own camera key; from then on that phone can only take this bag's photos,
  until the session ends or runs out. Only hashes of the token and the key are kept.
* **The session code.** Four characters she writes on paper with today's date; her
  first photo in each session (the first slot, normally the front) shows the paper next
  to the bag. The photo service gets the code to check it.
* **Two random checks.** At two random points the phone asks for a pose the server chose
  (such as "Turn the bag to show its base"); she has seconds to take it. A late one is
  asked again with a new pose. Staff see them at review.
* **The stamp.** Each photo keeps the session code and when our server received it
  ("7K4Q · 12 DEC 14:07 · SAMWAB CAMERA"); the website shows it on the photo. The stored
  image itself stays clean for the photo service.
* **Asleep.** A phone that hasn't asked for its session for ``ASLEEP_AFTER`` shows as
  asleep on the computer; her photos stay.

A browser can't prove a photo wasn't of another screen; the code, the random poses and
the photo service's reuse check make that hard. With ``SELL_LIVE_CAMERA_ONLY`` on,
uploads are refused and the check needs live photos.
"""

import hashlib
import random
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from apps.inventory.pieces.photos import PreparedPhoto
from apps.inventory.submissions import selectors
from apps.inventory.submissions import services as submissions
from apps.inventory.submissions.enums import PoseCheckStatus
from apps.inventory.submissions.exceptions import (
    CameraAlreadyPairedError,
    CameraKeyInvalidError,
    CameraLinkInvalidError,
    CameraSessionNotOpenError,
    CameraSessionOverError,
    CodePhotoFirstError,
    PoseCheckDueError,
    PoseCheckMissedError,
    PoseCheckNotAskedError,
)
from apps.inventory.submissions.models import (
    CapturePoseCheck,
    CaptureSession,
    SellSubmission,
    SubmissionPhoto,
)
from apps.platform.audit import services as audit
from apps.platform.core.ids import new_uuid
from apps.users.accounts.models import User

SESSION_LIFE = timedelta(minutes=30)
ASLEEP_AFTER = timedelta(seconds=30)
# Her phone counts down this long; our server allows 10 seconds more for the upload
# (build E54a: the Figma's 0:08 was too short to turn a bag round in the first live test).
POSE_SECONDS = 20
POSE_GRACE = timedelta(seconds=30)
# Only when the session was last seen this long ago is "last seen" written again.
SEEN_EVERY = timedelta(seconds=5)
# No look-alike characters (0/O, 1/I/L, 2/Z, 5/S, 6/G, 8/B).
CODE_ALPHABET = "ACDEFHJKMNPRTUVWXY3479"
# Poses that suit any bag, said the way her phone shows them.
POSES = {
    "base": "Turn the bag to show its base, then take the photo.",
    "handle": "Hold the bag up by its handle with one hand, then take the photo.",
    "side": "Stand the bag on its side, then take the photo.",
    "hand": "Put your open hand flat next to the bag, then take the photo.",
    "inside": "Open the bag so we see inside, then take the photo.",
    "back": "Turn the bag round to show its back, then take the photo.",
}
CHECKS = 2
# What her computer shows about the session (``state``).
STATES = ("none", "waiting", "connected", "asleep", "ended", "expired")


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def pair_url(token: str) -> str:
    """The QR code's link: the website's camera page for this token."""
    return f"{settings.FRONTEND_URL}/sell/camera/{token}"


# ---------- on her computer ----------


@transaction.atomic
def start(submission: SellSubmission, *, by: User) -> tuple[CaptureSession, str]:
    """A new session for her bag (any open one ends). Returns it and the raw pairing token,
    which is shown once, in the QR code."""
    locked = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    submissions._require_open(locked)
    now = timezone.now()
    for old in CaptureSession.objects.filter(submission=locked, ended_at__isnull=True):
        _end(old, at=now, by=by, why="new_session")
    token = secrets.token_urlsafe(24)
    session = CaptureSession.objects.create(
        submission=locked,
        started_by=by,
        code="".join(secrets.choice(CODE_ALPHABET) for _ in range(4)),
        pair_token_hash=_hash(token),
        expires_at=now + SESSION_LIFE,
    )
    slots = max(len(selectors.slots(locked)), CHECKS + 2)
    picker = random.SystemRandom()
    after = sorted(picker.sample(range(1, slots), CHECKS))  # never before the code photo
    for number, (pose, after_photos) in enumerate(
        zip(picker.sample(sorted(POSES), CHECKS), after, strict=True), start=1
    ):
        CapturePoseCheck.objects.create(
            session=session,
            number=number,
            pose=pose,
            prompt=POSES[pose],
            after_photos=after_photos,
        )
    audit.record("camera_session_started", locked, by=by, changes={"session": str(session.pk)})
    return session, token


@transaction.atomic
def reconnect(submission: SellSubmission, *, by: User) -> tuple[CaptureSession, str]:
    """A new link for her open session, so a phone can be the camera again (build E54b).

    The same session goes on: its code, time, photos and random checks stay, and so does the
    code photo. Any phone that was the camera stops being it (its key no longer works), so one
    phone is the camera at a time. Returns the session and the new raw pairing token.
    """
    locked = SellSubmission.objects.select_for_update().get(pk=submission.pk)
    submissions._require_open(locked)
    session = (
        CaptureSession.objects.select_for_update()
        .filter(submission=locked, ended_at__isnull=True)
        .first()
    )
    if session is None or state(session) in ("ended", "expired"):
        raise CameraSessionNotOpenError()
    token = secrets.token_urlsafe(24)
    session.pair_token_hash = _hash(token)
    session.camera_key_hash = ""
    session.paired_at = None
    session.last_seen_at = None
    session.save(
        update_fields=[
            "pair_token_hash",
            "camera_key_hash",
            "paired_at",
            "last_seen_at",
            "updated_at",
        ]
    )
    audit.record("camera_reconnect_link", locked, by=by, changes={"session": str(session.pk)})
    return session, token


def current(submission: SellSubmission) -> CaptureSession | None:
    """Her bag's open session, else its last one (for the computer's monitor)."""
    return (
        CaptureSession.objects.filter(submission=submission)
        .select_related("code_photo")
        .prefetch_related("pose_checks")
        .order_by("ended_at", "-created_at")  # open (no end) first
        .first()
    )


@transaction.atomic
def end(submission: SellSubmission, *, by: User) -> CaptureSession | None:
    """She ends the session on her computer ("End the session"). Her photos stay."""
    found = (
        CaptureSession.objects.select_for_update()
        .filter(submission=submission, ended_at__isnull=True)
        .first()
    )
    if found is not None:
        _end(found, at=timezone.now(), by=by, why="ended_by_seller")
    return current(submission)


def _end(session: CaptureSession, *, at: datetime, by: User | None, why: str) -> None:
    session.ended_at = at
    session.save(update_fields=["ended_at", "updated_at"])
    audit.record(
        "camera_session_ended",
        session.submission,
        by=by,
        changes={"session": str(session.pk), "why": why},
    )


def state(session: CaptureSession | None, *, now: datetime | None = None) -> str:
    """none, waiting (no phone yet), connected, asleep, ended or expired."""
    if session is None:
        return "none"
    now = now or timezone.now()
    if session.ended_at is not None:
        return "ended"
    if now >= session.expires_at:
        return "expired"
    if session.paired_at is None:
        return "waiting"
    seen = session.last_seen_at or session.paired_at
    return "asleep" if now - seen > ASLEEP_AFTER else "connected"


def seconds_left(session: CaptureSession, *, now: datetime | None = None) -> int:
    left = (session.expires_at - (now or timezone.now())).total_seconds()
    return max(int(left), 0) if session.ended_at is None else 0


# ---------- on her phone ----------


@transaction.atomic
def pair(token: str, *, device: str = "") -> tuple[CaptureSession, str]:
    """The phone opened the QR link: it becomes the camera. Returns its raw camera key."""
    session = (
        CaptureSession.objects.select_for_update()
        .filter(pair_token_hash=_hash(token or ""))
        .first()
    )
    if session is None:
        raise CameraLinkInvalidError()
    if state(session) in ("ended", "expired"):
        raise CameraSessionOverError()
    if session.paired_at is not None:
        raise CameraAlreadyPairedError()
    key = secrets.token_urlsafe(32)
    now = timezone.now()
    session.camera_key_hash = _hash(key)
    session.paired_at = now
    session.last_seen_at = now
    session.device_label = device_label(device)
    session.save(
        update_fields=[
            "camera_key_hash",
            "paired_at",
            "last_seen_at",
            "device_label",
            "updated_at",
        ]
    )
    audit.record(
        "camera_paired",
        session.submission,
        by=None,
        changes={"session": str(session.pk), "device": session.device_label},
    )
    return session, key


def device_label(user_agent: str) -> str:
    """What the computer calls her phone ("iPhone connected")."""
    agent = user_agent or ""
    for name in ("iPhone", "iPad", "Android"):
        if name in agent:
            return name
    return "Phone"


def for_camera(key: str, *, lock: bool = False) -> CaptureSession:
    """The session this phone is the camera for, while it is open. Marks it seen."""
    found = CaptureSession.objects.filter(camera_key_hash=_hash(key or "")) if key else None
    session = (found.select_for_update() if lock else found).first() if found is not None else None
    if session is None:
        raise CameraKeyInvalidError()
    now = timezone.now()
    if state(session, now=now) in ("ended", "expired"):
        raise CameraSessionOverError()
    if session.last_seen_at is None or now - session.last_seen_at >= SEEN_EVERY:
        CaptureSession.objects.filter(pk=session.pk).update(last_seen_at=now)
        session.last_seen_at = now
    return session


@dataclass
class PhoneView:
    """What her phone's camera screen needs."""

    session: CaptureSession
    pose_check: CapturePoseCheck | None
    code_photo_slot: str


@transaction.atomic
def phone_view(key: str) -> PhoneView:
    """Her session on the phone; asks for a random check when one is due (its countdown
    starts now)."""
    session = for_camera(key, lock=True)
    return PhoneView(session, _due_check(session, ask=True), _first_slot(session.submission))


def _first_slot(submission: SellSubmission) -> str:
    found = selectors.slots(submission)
    return found[0].shot.code if found else ""


def _due_check(session: CaptureSession, *, ask: bool) -> CapturePoseCheck | None:
    """The random check due now, if any (``ask``: start its countdown, and give a new pose
    to one whose time ran out, so her phone moves on without a refused photo)."""
    check = (
        CapturePoseCheck.objects.select_for_update()
        .filter(session=session, status__in=(PoseCheckStatus.WAITING, PoseCheckStatus.ASKED))
        .filter(after_photos__lte=session.photos_taken)
        .order_by("number")
        .first()
    )
    if (
        check is not None
        and ask
        and check.status == PoseCheckStatus.ASKED
        and check.asked_at is not None
        and timezone.now() - check.asked_at > POSE_GRACE
    ):
        _ask_again(session, check)
    if check is not None and ask and check.status == PoseCheckStatus.WAITING:
        check.status = PoseCheckStatus.ASKED
        check.asked_at = timezone.now()
        check.save(update_fields=["status", "asked_at", "updated_at"])
    return check


def take_photo(key: str, *, slot: str, photo: PreparedPhoto) -> SubmissionPhoto:
    """A live photo for one slot. The first in a session is the code photo (first slot);
    a due random check comes first."""
    with transaction.atomic():
        session = for_camera(key, lock=True)
        if _due_check(session, ask=False) is not None:
            raise PoseCheckDueError()
        first = _first_slot(session.submission)
        if session.code_photo_id is None and slot != first:
            raise CodePhotoFirstError(
                "Start with the first photo: the bag with your session code written on paper "
                "next to it."
            )
    now = timezone.now()
    row = submissions.add_photo(
        session.submission,
        slot=slot,
        photo=photo,
        by=session.submission.seller,
        live={"capture_session": session, "taken_at": now, "stamp": stamp(session.code, now)},
    )
    with transaction.atomic():
        locked = CaptureSession.objects.select_for_update().get(pk=session.pk)
        locked.photos_taken += 1
        if locked.code_photo_id is None:
            locked.code_photo = row
        locked.save(update_fields=["photos_taken", "code_photo", "updated_at"])
    return row


def stamp(code: str, at: datetime) -> str:
    """ "7K4Q · 12 DEC 14:07 · SAMWAB CAMERA", in the vault's time (Chicago)."""
    local = at.astimezone(ZoneInfo(settings.VAULT_TIMEZONE))
    return f"{code} · {local.day} {local.strftime('%b').upper()} {local:%H:%M} · SAMWAB CAMERA"


def take_pose(key: str, *, photo: PreparedPhoto) -> CapturePoseCheck:
    """The photo for the random check on her screen, in time; a late one is asked again
    with a new pose (``PoseCheckMissedError``)."""
    name = default_storage.save(
        f"submissions/checks/{new_uuid()}.{photo.extension}", ContentFile(photo.content)
    )
    missed = False
    try:
        with transaction.atomic():
            session = for_camera(key, lock=True)
            check = _due_check(session, ask=False)
            if check is None or check.status != PoseCheckStatus.ASKED or check.asked_at is None:
                raise PoseCheckNotAskedError()
            now = timezone.now()
            if now - check.asked_at > POSE_GRACE:
                _ask_again(session, check)
                missed = True
            else:
                check.status = PoseCheckStatus.DONE
                check.taken_at = now
                check.file = name
                check.sha256 = photo.sha256
                check.save()
                audit.record(
                    "pose_check_done",
                    session.submission,
                    by=None,
                    changes={"session": str(session.pk), "number": check.number},
                )
    except BaseException:
        default_storage.delete(name)
        raise
    if missed:
        default_storage.delete(name)
        raise PoseCheckMissedError()
    return check


def _ask_again(session: CaptureSession, check: CapturePoseCheck) -> None:
    used = set(session.pose_checks.values_list("pose", flat=True))
    pose = random.SystemRandom().choice(sorted(set(POSES) - used) or sorted(POSES))
    check.pose = pose
    check.prompt = POSES[pose]
    check.status = PoseCheckStatus.WAITING
    check.asked_at = None
    check.missed += 1
    check.save()
    audit.record(
        "pose_check_missed",
        session.submission,
        by=None,
        changes={"session": str(session.pk), "number": check.number, "missed": check.missed},
    )


# ---------- the check ----------


def live_gaps(submission: SellSubmission) -> list[dict[str, Any]]:
    """With live photos only: what still stops her check (empty when nothing does).

    Every current photo must come from the live camera, and one session must have its
    code photo and both random checks done."""
    gaps: list[dict[str, Any]] = []
    for slot in selectors.slots(submission):
        if slot.photo is not None and slot.photo.capture_session_id is None:
            gaps.append(
                {
                    "field": slot.shot.code,
                    "code": "not_live",
                    "message": f"{slot.shot.name}: take this photo again with the Samwab camera.",
                }
            )
    complete = CaptureSession.objects.filter(
        submission=submission, code_photo__isnull=False
    ).exclude(pose_checks__status__in=(PoseCheckStatus.WAITING, PoseCheckStatus.ASKED))
    if not complete.filter(pose_checks__status=PoseCheckStatus.DONE).exists():
        gaps.append(
            {
                "field": "random_checks",
                "code": "checks_missing",
                "message": "Finish a camera session: the photo with your session code and the "
                "two random checks.",
            }
        )
    return gaps
