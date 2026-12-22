"""Tests for apps.inventory.pieces.photos: every upload is checked and cleaned before it is kept."""

import hashlib
import io
from typing import Any

import pytest
from PIL import Image

from apps.inventory.pieces import photos
from apps.inventory.pieces.tests import images
from apps.inventory.pieces.tests.images import GPS_IFD, upload


def reopen(prepared: photos.PreparedPhoto) -> Image.Image:
    return Image.open(io.BytesIO(prepared.content))


# ---------- accepted photos ----------


def test_a_phone_photo_loses_its_location_and_other_hidden_data() -> None:
    prepared = photos.prepare(upload(images.jpeg(with_location=True)))

    kept = reopen(prepared)
    assert kept.format == "JPEG"
    assert dict(kept.getexif()) == {}
    assert kept.getexif().get_ifd(GPS_IFD) == {}
    assert "xmp" not in kept.info
    assert b"GPSLatitude" not in prepared.content
    assert b"PhoneMaker" not in prepared.content


def test_what_is_kept_is_described_exactly() -> None:
    prepared = photos.prepare(upload(images.jpeg((800, 600))))

    assert (prepared.width, prepared.height) == (800, 600)
    assert prepared.extension == "jpg"
    assert prepared.sha256 == hashlib.sha256(prepared.content).hexdigest()


def test_a_sideways_phone_photo_is_turned_upright_before_its_data_goes() -> None:
    # Orientation 6 means "turn 90 degrees to show it": without it, the photo would lie on its side.
    prepared = photos.prepare(upload(images.jpeg((800, 600), orientation=6)))

    assert (prepared.width, prepared.height) == (600, 800)


def test_a_png_stays_a_png_and_keeps_its_transparency() -> None:
    prepared = photos.prepare(upload(images.png(), "flaw.png", "image/png"))

    assert prepared.extension == "png"
    assert reopen(prepared).mode == "RGBA"


def test_a_webp_stays_a_webp_without_its_hidden_data() -> None:
    prepared = photos.prepare(upload(images.webp(), "shot.webp", "image/webp"))

    assert prepared.extension == "webp"
    assert dict(reopen(prepared).getexif()) == {}


def test_the_name_the_file_had_is_not_trusted() -> None:
    """The format comes from the bytes, never from the file name or the browser's label."""
    prepared = photos.prepare(upload(images.png(), "holiday.jpg", "image/jpeg"))

    assert prepared.extension == "png"


# ---------- refused photos ----------


@pytest.mark.parametrize(
    ("content", "why"),
    [
        (b"just some text, not a picture", "not_an_image"),
        (images.gif(), "format"),
        (images.animated_png(), "animated"),
        (images.jpeg()[:400], "not_an_image"),  # cut off half way
        (b"", "not_an_image"),
    ],
)
def test_anything_that_is_not_one_still_photo_is_refused(content: bytes, why: str) -> None:
    with pytest.raises(photos.PhotoRejectedError) as refused:
        photos.prepare(upload(content))

    assert refused.value.reason == why


def test_a_file_over_the_size_limit_is_refused_before_it_is_opened(
    settings: Any,
) -> None:
    settings.PHOTO_MAX_BYTES = 1_000

    with pytest.raises(photos.PhotoRejectedError) as refused:
        photos.prepare(upload(images.jpeg()))

    assert refused.value.reason == "too_large"


def test_an_image_with_too_many_pixels_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A small file can unpack into a huge image (a "decompression bomb")."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1_000)

    with pytest.raises(photos.PhotoRejectedError) as refused:
        photos.prepare(upload(images.jpeg((100, 100))))

    assert refused.value.reason == "too_many_pixels"


def test_each_refusal_has_a_message_staff_can_act_on() -> None:
    with pytest.raises(photos.PhotoRejectedError) as refused:
        photos.prepare(upload(images.gif()))

    assert "JPEG, PNG, WebP or HEIC" in str(refused.value)


def test_a_palette_png_keeps_its_see_through_colour() -> None:
    prepared = photos.prepare(upload(images.palette_png(), "logo.png", "image/png"))

    with Image.open(io.BytesIO(prepared.content)) as cleaned:
        assert cleaned.mode == "P"
        assert cleaned.info["transparency"] == 0


def test_an_iphone_heic_photo_is_kept_as_a_clean_jpeg() -> None:
    """Build E38: iPhones save HEIC by default; it is stored as a JPEG, without its data."""
    from pillow_heif import from_pillow

    picture = Image.new("RGBA", (640, 480), (40, 90, 160, 255))
    out = io.BytesIO()
    heif = from_pillow(picture)
    heif.info["exif"] = b"Exif\x00\x00II*\x00\x08\x00\x00\x00\x00\x00"
    heif.save(out, quality=70)

    prepared = photos.prepare(upload(out.getvalue(), name="IMG_0042.HEIC"))

    assert prepared.extension == "jpg"
    assert prepared.source_format == "HEIF"
    assert (prepared.width, prepared.height) == (640, 480)
    clean = reopen(prepared)
    assert clean.format == "JPEG"
    assert clean.mode == "RGB"
    assert not clean.getexif()


# ---------- memory (build E63) ----------


@pytest.fixture
def small_limit(settings: Any) -> int:
    settings.PHOTO_MAX_SIDE = 400
    return 400


@pytest.mark.parametrize(
    ("size", "kept"),
    [
        ((1600, 1200), (400, 300)),  # a JPEG decoded at 1/4: exactly the limit
        ((1000, 750), (250, 188)),  # 1/2 is 500, too large: decoded at 1/4
        ((3600, 2700), (400, 300)),  # 1/8 is still 450: then made exact
        ((400, 300), (400, 300)),  # within the limit: untouched
    ],
)
def test_a_large_jpeg_is_decoded_smaller_and_kept_within_the_limit(
    small_limit: int, size: tuple[int, int], kept: tuple[int, int]
) -> None:
    prepared = photos.prepare(upload(images.jpeg(size, with_location=True)))

    assert (prepared.width, prepared.height) == kept
    image = reopen(prepared)
    assert image.size == kept
    assert not image.getexif() and "exif" not in image.info


def test_a_large_sideways_jpeg_is_smaller_and_still_upright(small_limit: int) -> None:
    prepared = photos.prepare(upload(images.jpeg((1600, 1200), orientation=6)))

    assert (prepared.width, prepared.height) == (300, 400)
    assert not reopen(prepared).getexif()


def test_a_large_png_or_webp_is_made_smaller_too(small_limit: int) -> None:
    png = photos.prepare(upload(images.png((900, 600))))
    webp = photos.prepare(upload(images.webp((600, 900))))

    assert (png.width, png.height, png.extension) == (400, 267, "png")
    assert (webp.width, webp.height, webp.extension) == (267, 400, "webp")


def test_the_live_limit_keeps_phone_and_camera_photos_sharp(settings: Any) -> None:
    # Above the 2000 px the sell flow asks for and the largest size shown (zoom).
    assert settings.PHOTO_SIZES["zoom"] < settings.PHOTO_MAX_SIDE
    assert settings.PHOTO_MAX_SIDE >= 3840  # the live camera's widest photo stays whole
