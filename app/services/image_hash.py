"""Photo fingerprint for the reused-photo check (no tokens, a few milliseconds).

Catches an audit photo that is the old tagging photo uploaded again: the exact same file
(SHA-256), or the same picture re-saved or re-compressed (a 64-bit difference hash at most
REUSED_PHOTO_MAX_DISTANCE bits apart). A genuinely new photo of the same asset, taken later by
hand, differs by far more than that.
"""

from __future__ import annotations

from app.core import config
from app.core.constants import AUDIT, TAGGING


def dhash(image) -> int | None:
    """64-bit difference hash: greyscale 9x8, compare each pixel with its right neighbour."""
    try:
        small = image.convert("L").resize((9, 8))
        px = list(small.getdata())
        value = 0
        for row in range(8):
            for col in range(8):
                left = px[row * 9 + col]
                right = px[row * 9 + col + 1]
                value = (value << 1) | (1 if left > right else 0)
        return value
    except Exception:
        return None


def distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def find_reused_photos(photos) -> list[tuple]:
    """(audit_photo, tagging_photo, distance) for every audit photo that repeats a tagging photo."""
    if not config.REUSED_PHOTO_CHECK_ENABLED:
        return []
    tagging = [p for p in photos if p.slot == TAGGING and p.opened]
    audit = [p for p in photos if p.slot == AUDIT and p.opened]
    found = []
    for a in audit:
        best = None
        for t in tagging:
            if a.sha256 and a.sha256 == t.sha256:
                best = (t, 0)
                break
            if a.fingerprint is not None and t.fingerprint is not None:
                d = distance(a.fingerprint, t.fingerprint)
                if d <= config.REUSED_PHOTO_MAX_DISTANCE and (best is None or d < best[1]):
                    best = (t, d)
        if best is not None:
            found.append((a, best[0], best[1]))
    return found
