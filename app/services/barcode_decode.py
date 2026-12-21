"""Deterministic QR/barcode decoding of the tag label.

The on/off switches read app.core.config. The retry ladder is off by default
(BARCODE_DECODE_ENHANCE_ENABLED=false).

Purely additive to the vision-based tag read: every function here returns an
empty result on any failure, so a decode miss leaves the vision path unchanged.
A decoded symbol carries its own checksum/ECC, so it is either correct or absent
- it cannot misread a digit the way OCR can.
"""

from __future__ import annotations

import base64
import io
import logging

from app.core import config

# Soft import: a missing or broken native wheel must degrade to vision-only,
# never take down the app at import time.
try:
    import zxingcpp as _zxing
except Exception as _import_error:  # pragma: no cover - depends on the machine
    _zxing = None
    logging.warning(
        f"Barcode decoding unavailable, falling back to vision-only tag read: {_import_error}"
    )


# Symbologies whose checksum/ECC is strong enough to trust without a second opinion.
# Anything outside this set is ignored rather than fed into tag resolution.
TRUSTED_FORMATS = frozenset({
    "QRCode",
    "MicroQRCode",
    "RMQRCode",
    "DataMatrix",
    "Aztec",
    "PDF417",
    "Code128",
    "Code93",
    "EAN13",
    "EAN8",
    "UPCA",
    "UPCE",
    "ITF",
})


def barcode_decode_enabled() -> bool:
    """Kill-switch. Decoding is on unless explicitly disabled."""
    return config.BARCODE_DECODE_ENABLED


def barcode_enhance_enabled() -> bool:
    """Kill-switch for the retry ladder below. OFF unless explicitly enabled (audit default)."""
    return config.BARCODE_DECODE_ENHANCE_ENABLED


def _enhanced_variants(image):
    """Cheapest-first retries for a label the plain read could not decode.

    zxing already tries 90/270 rotation, downscaling and inversion by default, so nothing here
    repeats those. What it does NOT do is help a SMALL symbol in a large frame, or one flattened
    by glare: the plant tags are a few hundred pixels of QR inside a 720p photo.
    """
    from PIL import Image, ImageFilter, ImageOps

    grey = image.convert("L")

    def upscaled(img, factor=2):
        return img.resize((img.width * factor, img.height * factor), Image.LANCZOS)

    # (variant image, read kwargs)
    yield upscaled(ImageOps.autocontrast(grey)).convert("RGB"), {}
    yield grey.filter(ImageFilter.SHARPEN).convert("RGB"), {}
    yield upscaled(image.convert("RGB")), {"binarizer": _zxing.Binarizer.GlobalHistogram}

    # Last: stretch the contrast of each REGION rather than the frame. A tag covering ~5% of
    # the frame barely moves a whole-frame histogram, so local contrast is what matters.
    for tile in _tiles(image):
        yield tile, {}


def _tiles(image, grid: int = 2, overlap: float = 0.5):
    """Half-frame windows at 50% overlap, each locally contrast-stretched and upscaled."""
    from PIL import Image, ImageOps

    width, height = image.size
    tile_w, tile_h = width // grid, height // grid
    step_x, step_y = max(int(tile_w * (1 - overlap)), 1), max(int(tile_h * (1 - overlap)), 1)
    for top in range(0, max(height - tile_h, 0) + 1, step_y):
        for left in range(0, max(width - tile_w, 0) + 1, step_x):
            crop = image.crop((left, top, left + tile_w, top + tile_h)).convert("L")
            crop = ImageOps.autocontrast(crop)
            yield crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS).convert("RGB")


def _has_trusted(results) -> bool:
    """Whether any decoded symbol is one decode_codes_from_image will keep."""
    return any(
        _normalize_format(getattr(r, "format", "")) in _TRUSTED_FORMATS_NORMALIZED
        and (getattr(r, "text", "") or "").strip()
        for r in results or []
    )


def _read_symbols(image, request_id: str = "", label: str = "barcode"):
    """Plain read, then the enhancement ladder only if it found no TRUSTED symbol."""
    plain = _zxing.read_barcodes(image.convert("RGB"))
    if _has_trusted(plain) or not barcode_enhance_enabled():
        return plain

    for index, (variant, kwargs) in enumerate(_enhanced_variants(image), start=1):
        try:
            results = _zxing.read_barcodes(variant, **kwargs)
        except Exception as e:  # a variant must never break the decode path
            logging.warning(f"[{request_id}] Decode retry {index} failed on {label}: {e}")
            continue
        if _has_trusted(results):
            logging.info(f"[{request_id}] Decoded {label} on retry {index} after a plain miss")
            return results
    return plain


def decoder_available() -> bool:
    return _zxing is not None


def _normalize_format(value) -> str:
    """Canonical symbology name, tolerant of zxing-cpp version differences.

    Across versions the format renders as "QRCode", "QR Code", or "BarcodeFormat.QRCode".
    """
    name = str(value or "")
    if "." in name:
        name = name.rsplit(".", 1)[-1]
    for ch in (" ", "_", "-"):
        name = name.replace(ch, "")
    return name.upper()


_TRUSTED_FORMATS_NORMALIZED = frozenset(_normalize_format(f) for f in TRUSTED_FORMATS)


def _classify(text: str, user_tagnumber) -> str:
    """Label a decoded payload so it slots into the existing code-type vocabulary."""
    val = str(text).strip()
    user = str(user_tagnumber).strip() if user_tagnumber else ""
    if user and val == user:
        return "asset_tag"
    if val.isdigit() and 4 <= len(val) <= 20:
        return "asset_tag"
    return "barcode"


def decode_codes_from_image(
    b64_string: str | None,
    user_tagnumber=None,
    request_id: str = "",
    label: str = "barcode",
) -> list[dict]:
    """Decode every readable symbol in an image. Returns [] on any failure."""
    if not b64_string or _zxing is None or not barcode_decode_enabled():
        return []

    try:
        raw = base64.b64decode(b64_string)
        with io.BytesIO(raw) as buffer:
            from PIL import Image

            with Image.open(buffer) as image:
                results = _read_symbols(image, request_id, label)
    except Exception as e:
        logging.warning(f"[{request_id}] Barcode decode failed on {label} image: {e}")
        return []

    codes: list[dict] = []
    seen: set[str] = set()
    for result in results or []:
        text = (getattr(result, "text", "") or "").strip()
        if not text or text in seen:
            continue
        fmt = _normalize_format(getattr(result, "format", ""))
        if fmt not in _TRUSTED_FORMATS_NORMALIZED:
            logging.info(f"[{request_id}] Ignoring untrusted symbology {fmt!r} on {label}")
            continue
        seen.add(text)
        codes.append({
            "type": _classify(text, user_tagnumber),
            "value": text,
            "format": fmt,
            "source": "decoded",
            "image": label,
        })

    if codes:
        logging.info(
            f"[{request_id}] Decoded {len(codes)} symbol(s) from {label} image: "
            + ", ".join(f"{c['format']}={c['value']}" for c in codes)
        )
    return codes


def decoded_values(codes: list[dict] | None) -> list[str]:
    """Ordered, de-duplicated payloads of decoded symbols only."""
    values: list[str] = []
    seen: set[str] = set()
    for entry in codes or []:
        if entry.get("source") != "decoded":
            continue
        val = str(entry.get("value", "")).strip()
        if val and val not in seen:
            seen.add(val)
            values.append(val)
    return values
