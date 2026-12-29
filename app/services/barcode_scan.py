"""Background zxing scan of every photo (on our server, no tokens).

- One normal scan per photo, all photos in parallel, started before the Gemini calls. Big photos
  wait until there is room for them in memory (services/photo_memory.py).
- No early stop for the normal scan: it is fast, and a full scan catches two different tags
  in one slot.
- A second scan of enlarged photos looks for a small QR code, only for a time (tagging or audit) in
  which the normal scan found no tag number (`scan_enlarged_photos`).
- The retry ladder (enhanced copies of the photo) runs only when BARCODE_DECODE_ENHANCE_ENABLED
  is on: only on photos the normal scan missed, slot by slot, stopping as soon as the slot has a
  tag-like number, and within BARCODE_LADDER_TIME_CAP_SEC.
Each photo's result is stored on it as soon as that photo finishes, so the pipeline can use
whatever has been found when it stops waiting.
"""

from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

from PIL import Image

from app.core import config
from app.core.constants import SLOTS
from app.services import barcode_decode as bd
from app.services.photo_memory import room_for
from app.services.tag_logic import is_tag_like

logger = logging.getLogger("audit")

_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="zxing")

# A bigger photo is not enlarged: its codes are large enough, and the copy would need too much memory.
ENLARGE_MAX_PIXELS = 5_000_000


def _codes(results) -> list[dict]:
    codes: list[dict] = []
    seen: set[str] = set()
    for result in results or []:
        text = (getattr(result, "text", "") or "").strip()
        fmt = bd._normalize_format(getattr(result, "format", ""))
        if not text or text in seen or fmt not in bd._TRUSTED_FORMATS_NORMALIZED:
            continue
        seen.add(text)
        codes.append({"value": text, "format": fmt})
    return codes


def scan_bytes(raw: bytes, *, ladder: bool = False, deadline: float | None = None) -> list[dict]:
    """Scan one original photo. ladder=False: the normal scan; ladder=True: enhanced copies only."""
    if not raw or not bd.decoder_available() or not config.BARCODE_DECODE_ENABLED:
        return []
    try:
        with Image.open(BytesIO(raw)) as image:
            if not ladder:
                # A JPEG is opened straight in black and white, at full size: zxing uses no colour,
                # and it needs about a third of the memory. Other formats are opened as they are.
                image.draft("L", image.size)
                grey = image.mode == "L"
                with room_for(image.width * image.height):
                    image.load()
                    return _codes(bd._zxing.read_barcodes(image if grey else image.convert("RGB")))
            image.load()
            for variant, kwargs in bd._enhanced_variants(image):
                if deadline is not None and time.monotonic() > deadline:
                    break
                try:
                    results = bd._zxing.read_barcodes(variant, **kwargs)
                except Exception:
                    continue
                if bd._has_trusted(results):
                    return _codes(results)
    except Exception as e:
        logger.warning(f"zxing scan failed: {e}")
    return []


def scan_enlarged(raw: bytes) -> list[dict]:
    """Look for QR codes in a black and white copy of one photo at twice its size."""
    if not raw or not bd.decoder_available() or not config.BARCODE_DECODE_ENABLED:
        return []
    try:
        with Image.open(BytesIO(raw)) as image:
            image.draft("L", image.size)
            width, height = image.size
            if width * height > ENLARGE_MAX_PIXELS:
                return []
            with room_for(width * height):
                big = image.convert("L").resize((width * 2, height * 2), Image.Resampling.BILINEAR)
                return _codes(bd._zxing.read_barcodes(big, formats=bd._zxing.BarcodeFormat.QRCode))
    except Exception as e:
        logger.warning(f"second zxing scan failed: {e}")
    return []


def _has_tag_number(photos) -> bool:
    return any(is_tag_like(c["value"]) for p in photos for c in p.codes)


async def scan_photos(photos) -> None:
    """Scan every opened photo; results land on photo.codes as each one finishes."""
    loop = asyncio.get_running_loop()
    targets = [p for p in photos if p.opened and p.original]
    started = time.monotonic()

    async def _plain(photo):
        photo.codes = await loop.run_in_executor(_EXECUTOR, scan_bytes, photo.original)

    await asyncio.gather(*(_plain(p) for p in targets))

    if config.BARCODE_DECODE_ENHANCE_ENABLED:
        deadline = time.monotonic() + config.BARCODE_LADDER_TIME_CAP_SEC
        for slot in SLOTS:
            slot_photos = [p for p in targets if p.slot == slot]
            if _has_tag_number(slot_photos):
                continue
            for photo in slot_photos:
                if photo.codes:
                    continue
                if time.monotonic() > deadline:
                    break
                codes = await loop.run_in_executor(
                    _EXECUTOR, lambda p=photo: scan_bytes(p.original, ladder=True, deadline=deadline)
                )
                if codes:
                    photo.codes = codes
                    logger.info(f"{photo.short_id} decoded on the retry ladder")
                    if _has_tag_number([photo]):
                        break

    found = {p.short_id: [c["value"] for c in p.codes] for p in targets if p.codes}
    logger.info(f"zxing done in {int((time.monotonic() - started) * 1000)} ms: {found or 'nothing found'}")


async def scan_enlarged_photos(photos, normal_scan) -> None:
    """The second scan. Runs after the normal scan, for a time in which that found no tag number.

    When the pipeline stops waiting it cancels this task, so a late result is never stored: the
    codes cannot change after the tag number was decided.
    """
    await asyncio.shield(normal_scan)
    loop = asyncio.get_running_loop()
    targets = []
    for slot in SLOTS:
        slot_photos = [p for p in photos if p.slot == slot and p.opened and p.original]
        if not _has_tag_number(slot_photos):
            targets += [p for p in slot_photos if not p.codes]
    if not targets:
        return
    started = time.monotonic()

    async def _enlarged(photo):
        photo.codes = await loop.run_in_executor(_EXECUTOR, scan_enlarged, photo.original)

    await asyncio.gather(*(_enlarged(p) for p in targets))
    found = {p.short_id: [c["value"] for c in p.codes] for p in targets if p.codes}
    logger.info(f"second zxing scan done in {int((time.monotonic() - started) * 1000)} ms: {found or 'nothing found'}")
