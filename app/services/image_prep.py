"""Photo preparation: open, blank-frame check, fingerprint, resize for Gemini.

The photo is turned upright from its EXIF orientation before resizing, because re-encoding drops
the EXIF tag and a phone photo would otherwise reach Gemini on its side.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from io import BytesIO

from PIL import Image, ImageOps

from app.core import config
from app.core.constants import photo_label, photo_name, photo_short_id
from app.services.image_hash import dhash
from app.services.photo_memory import MAX_PIXELS_JPEG, MAX_PIXELS_OTHER, ROOM_PIXELS, room_for

logger = logging.getLogger("audit")


@dataclass
class Photo:
    slot: str
    number: int  # 1-based upload order within its slot
    original: bytes | None = None  # the upload: used by zxing and the fingerprint only
    jpeg: bytes | None = None  # the resized copy sent to Gemini
    open_error: str | None = None  # could not be opened: the photo is dropped
    blank_reason: str | None = None  # black or one-tone frame: nothing can be seen
    original_size: tuple[int, int] | None = None
    resized_size: tuple[int, int] | None = None
    original_kb: int = 0
    sha256: str | None = None
    fingerprint: int | None = None
    # Filled in later by the pipeline.
    seen: dict | None = None  # what the audit call saw in it: shows, object, colour, tag_number, blurred
    codes: list[dict] = field(default_factory=list)  # zxing results: [{"value", "format"}]

    @property
    def label(self) -> str:
        return photo_label(self.slot, self.number)

    @property
    def name(self) -> str:
        return photo_name(self.slot, self.number)

    @property
    def short_id(self) -> str:
        return photo_short_id(self.slot, self.number)

    @property
    def opened(self) -> bool:
        return self.jpeg is not None and self.open_error is None

    @property
    def sendable(self) -> bool:
        """Opened and not blank: the photo is sent to Gemini."""
        return self.opened and not self.blank_reason

    @property
    def shows(self) -> str | None:
        """What the audit call said the photo shows: asset, tag_label, packaging or nothing."""
        return (self.seen or {}).get("shows")


def measure_frame_coverage(image) -> dict | None:
    """Share of the frame that is black, and share that is one flat tone."""
    try:
        small = image.convert("L")
        small.thumbnail((256, 256))
        px = sorted(small.getdata())
        n = len(px)
        if not n:
            return None
        median = px[n // 2]
        return {
            "dark": sum(1 for v in px if v < config.BLANK_IMAGE_DARK_LEVEL) / n,
            "flat": sum(1 for v in px if abs(v - median) <= config.BLANK_IMAGE_FLAT_TOLERANCE) / n,
            "median": median,
        }
    except Exception:
        return None


def is_frame_unusable(image) -> str | None:
    """A reason string when the frame carries nothing at all, else None.

    Uses pixel SHARES, not averages: the capture app burns a white date stamp into every
    photo, which an average-based check would mistake for content.
    """
    if not config.BLANK_IMAGE_GATE_ENABLED:
        return None
    cov = measure_frame_coverage(image)
    if cov is None:
        return None
    if cov["dark"] >= config.BLANK_IMAGE_DARK_FRACTION:
        return f"unlit frame ({cov['dark']:.0%} of pixels black)"
    if cov["flat"] >= config.BLANK_IMAGE_FLAT_FRACTION:
        return f"flat frame ({cov['flat']:.0%} of pixels one tone)"
    return None


def _pixel_limit(image) -> int:
    """MPO is a phone JPEG with a second picture in it. A CMYK JPEG cannot be scanned in black and white."""
    jpeg = image.format in ("JPEG", "MPO") and image.mode != "CMYK"
    return MAX_PIXELS_JPEG if jpeg else MAX_PIXELS_OTHER


def prepare_photo(photo: Photo) -> Photo:
    """Fill in the prepared fields of one photo. Never raises: a bad photo gets open_error."""
    raw = photo.original
    if not raw:
        photo.open_error = "empty file"
        return photo
    photo.original_kb = len(raw) // 1024
    if len(raw) > config.MAX_IMAGE_MB * 1024 * 1024:
        photo.open_error = f"larger than {config.MAX_IMAGE_MB} MB"
        return photo
    photo.sha256 = hashlib.sha256(raw).hexdigest()
    try:
        with Image.open(BytesIO(raw)) as opened:  # reads only the header: the size is known already
            full_size = opened.size
            limit = _pixel_limit(opened)
            if opened.width * opened.height > limit:
                photo.open_error = f"larger than {limit // 1_000_000} megapixels"
                return photo
            if opened.width * opened.height > ROOM_PIXELS:
                # JPEG only: a photo bigger than the whole room is opened at half width and height.
                opened.draft(None, (opened.width // 2, opened.height // 2))
            with room_for(opened.width * opened.height):
                opened.load()
                photo.original_size = full_size
                ImageOps.exif_transpose(opened, in_place=True)  # turned in place: no second copy in memory
                image = opened
                photo.blank_reason = is_frame_unusable(image)
                photo.fingerprint = dhash(image)
                if image.mode not in ("RGB", "L"):
                    image = image.convert("RGB")
                if image.width > config.IMAGE_MAX_EDGE or image.height > config.IMAGE_MAX_EDGE:
                    image.thumbnail((config.IMAGE_MAX_EDGE, config.IMAGE_MAX_EDGE), Image.Resampling.LANCZOS)
                with BytesIO() as out:
                    image.save(out, format="JPEG", quality=config.IMAGE_JPEG_QUALITY, optimize=True)
                    photo.jpeg = out.getvalue()
                photo.resized_size = image.size
    except Exception as e:
        photo.open_error = "not a readable image"
        photo.jpeg = None
        logger.warning(f"{photo.short_id} could not be opened: {type(e).__name__}: {e}")
    if photo.blank_reason:
        logger.warning(f"{photo.short_id} unusable: {photo.blank_reason}")
    return photo
