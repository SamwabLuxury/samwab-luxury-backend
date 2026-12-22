"""Check and clean a photo before it is kept.

Phone photos carry hidden data: the GPS position where they were taken (EXIF),
the camera, sometimes more (XMP). Pieces are photographed in homes and vaults,
so none of it may reach the public. ``prepare`` turns an upload into a clean
image: the pixels only, upright, in the same format.

Accepted: one still JPEG, PNG, WebP or HEIC image, up to ``settings.PHOTO_MAX_BYTES``
and Pillow's pixel limit (``Image.MAX_IMAGE_PIXELS``, against "decompression
bombs": small files that unpack into huge images). The format is read from the
bytes, never from the file name or the browser's label.

HEIC (iPhones' default, build E38) is read through ``pillow-heif`` and kept as a
JPEG: every browser and the photo service can open a JPEG, few can open HEIC.

Memory (build E63): the live server has 512 MB for two workers, and a 12 MP phone
photo is 36 MB once decoded. Before E63 every upload held three decoded copies at
once (the photo, the upright copy, the clean copy), about 100 MB for 12 MP and
200 MB for 24 MP, and the worker kept it: three out-of-memory restarts (14, 15 and
18 Dec). Now a photo is kept at most ``settings.PHOTO_MAX_SIDE`` pixels on its long
side (a JPEG is decoded straight at a smaller scale), it is turned upright in place,
and its hidden data is dropped from the same image instead of copying its pixels.
"""

import hashlib
import io
import warnings
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from apps.platform.core.exceptions import AppError

register_heif_opener()  # lets Pillow open HEIC/HEIF files

# Pillow format name -> file extension
FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
# Formats read but stored as another one: HEIC becomes a JPEG.
STORED_AS = {"HEIF": "JPEG"}
READABLE = [*FORMATS, *STORED_AS]

MESSAGES = {
    "not_an_image": "This file is not a photo we can read. Upload a JPEG, PNG, WebP or HEIC photo.",
    "format": "Upload a JPEG, PNG, WebP or HEIC photo.",
    "animated": "Upload a still photo, not an animation.",
    "too_large": "This photo is too large. Upload one of {limit} MB or less.",
    "too_many_pixels": "This photo has too many pixels. Upload a smaller one.",
}


class PhotoRejectedError(AppError):
    code = "photo_rejected"
    message = "Upload a JPEG, PNG, WebP or HEIC photo."

    def __init__(self, reason: str) -> None:
        limit = settings.PHOTO_MAX_BYTES // (1024 * 1024)
        super().__init__(MESSAGES[reason].format(limit=limit))
        self.reason = reason


@dataclass(frozen=True)
class PreparedPhoto:
    content: bytes
    extension: str
    width: int
    height: int
    sha256: str
    # The format the upload was read as, such as HEIF for an iPhone photo kept as a JPEG.
    source_format: str = ""


def _open(data: bytes) -> Image.Image:
    """Open and fully decode the image, so a damaged or oversized file fails here.

    A JPEG larger than ``PHOTO_MAX_SIDE`` is decoded at 1/2, 1/4 or 1/8 scale, the first that
    fits (a 24 MP photo is kept at 2856 px, a 48 MP one at 4032 px): a quarter of the memory or
    less. Other formats are decoded whole and made smaller by ``_fit``.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data), formats=READABLE)
            if image.format == "JPEG":
                # 1/2, 1/4 or 1/8: the smallest reduction that fits within the limit.
                factor = 1
                while max(image.size) / factor > settings.PHOTO_MAX_SIDE and factor < 8:
                    factor *= 2
                if factor > 1:
                    image.draft(None, (image.width // factor, image.height // factor))
            image.load()
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as error:
        raise PhotoRejectedError("too_many_pixels") from error
    except UnidentifiedImageError as error:
        # Pillow could not read it as one of the allowed formats: is it an image at all?
        raise PhotoRejectedError(_reason_for_unreadable(data)) from error
    except (OSError, SyntaxError, ValueError) as error:  # truncated or damaged
        raise PhotoRejectedError("not_an_image") from error
    return image


def _reason_for_unreadable(data: bytes) -> str:
    try:
        with Image.open(io.BytesIO(data)):
            return "format"  # an image, but not JPEG, PNG or WebP
    except Exception:
        return "not_an_image"


def _fit(image: Image.Image) -> Image.Image:
    """At most ``PHOTO_MAX_SIDE`` on the long side, never enlarged; keeps ``info`` (its EXIF
    still says which way is up)."""
    limit = settings.PHOTO_MAX_SIDE
    if max(image.size) > limit:
        info = image.info
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS, reducing_gap=3.0)
        image.info = info
    return image


def prepare(upload: Any) -> PreparedPhoto:
    """Check an uploaded file and return a clean copy, or raise ``PhotoRejectedError``."""
    if upload.size > settings.PHOTO_MAX_BYTES:
        raise PhotoRejectedError("too_large")
    upload.seek(0)
    data = upload.read()
    image = _open(data)
    del data  # the encoded file is no longer needed: free it before the work starts
    read_as = image.format or ""
    # A HEIC can hold several pictures (a burst, a Live Photo): its first is the photo.
    if read_as not in STORED_AS and getattr(image, "is_animated", False):
        raise PhotoRejectedError("animated")
    file_format = STORED_AS.get(read_as, read_as)

    # Smaller first, then upright in place (its EXIF says how), then only the pixels are kept:
    # every piece of hidden data is dropped from the image itself, no copy of the pixels.
    clean = _fit(image)
    ImageOps.exif_transpose(clean, in_place=True)
    if file_format == "JPEG" and clean.mode not in ("RGB", "L", "CMYK"):
        clean = clean.convert("RGB")  # a HEIC with transparency cannot be a JPEG as is
    # A palette PNG's transparent colour is part of the picture, not metadata.
    keep = {} if file_format == "JPEG" else {"transparency": clean.info.get("transparency")}
    clean.info = {key: value for key, value in keep.items() if value is not None}
    clean.getexif().clear()

    out = io.BytesIO()
    options: dict[str, Any] = {"JPEG": {"quality": 95}, "WEBP": {"quality": 95}}.get(
        file_format, {}
    )
    clean.save(out, file_format, **options)
    content = out.getvalue()
    return PreparedPhoto(
        content=content,
        extension=FORMATS[file_format],
        width=clean.width,
        height=clean.height,
        sha256=hashlib.sha256(content).hexdigest(),
        source_format=read_as,
    )
