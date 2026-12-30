"""The tag confirmation call: the tag of ONE time, read from the photos of that time alone.

The audit call sees both times at once. Although every photo has its label, Gemini can then write the
number of one time for a photo of the other time that does not show it. So a tag number that was read
and not scanned passes only when this call reads it too (docs/AUDIT_LOGIC.md section 6). The call is
told neither the number nor that there are other photos.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core import config
from app.prompts.loader import load_prompt
from app.services.gemini_client import GeminiResult, ImagePart, call_json
from app.services.tag_logic import VISION, TagReading, is_tag_like, numbers_match
from app.utils.text import clean_str

CONFIRM_MAX_OUTPUT_TOKENS = 512
# The audit waits for this call: a short time limit, and one retry.
CONFIRM_TIMEOUT_SEC = 10
CONFIRM_MAX_ATTEMPTS = 2


@dataclass
class TagLook:
    """What the photos of one time show on their own."""

    claimed: str  # the number that the audit call wrote for this time
    result: GeminiResult
    visible: bool = False  # an asset tag can be seen in at least one of the photos
    readings: list[TagReading] = field(default_factory=list)

    @property
    def confirmed(self) -> bool:
        return any(numbers_match(self.claimed, r.value, exact=False) for r in self.readings)


def _validate(data: dict) -> None:
    photos = data.get("photos")
    if not isinstance(photos, list) or not any(isinstance(p, dict) for p in photos):
        raise ValueError("the reply has no 'photos' list")


def _photo_of(entry: dict, index: int, photos: list):
    """The photo an entry is about: its label ("PHOTO 2"), else its place in the list."""
    match = re.search(r"\d+", str(entry.get("photo") or ""))
    number = int(match.group()) if match else index + 1
    return photos[min(max(number, 1), len(photos)) - 1]


async def look_at_tag(slot: str, photos, claimed: str) -> TagLook:
    """Read the tag in the photos of one slot. `claimed` is only compared with the answer, never sent."""
    ordered = sorted(photos, key=lambda p: p.number)
    result = await call_json(
        f"tag_confirm_{slot}", load_prompt("tag_confirm.md"),
        [ImagePart(f"PHOTO {i}", p.jpeg) for i, p in enumerate(ordered, start=1)],
        max_output_tokens=CONFIRM_MAX_OUTPUT_TOKENS, validate=_validate,
        media_resolution=config.PHOTO_MEDIA_RESOLUTION,
        timeout_sec=CONFIRM_TIMEOUT_SEC, max_attempts=CONFIRM_MAX_ATTEMPTS,
    )
    look = TagLook(claimed=claimed, result=result)
    if not result.ok:
        return look
    for index, entry in enumerate(result.data["photos"]):
        if not isinstance(entry, dict):
            continue
        numbers = entry.get("numbers")
        for value in numbers if isinstance(numbers, list) else [numbers]:
            number = (clean_str(value, 40) or "").replace(" ", "")
            if is_tag_like(number):
                look.readings.append(TagReading(number, VISION, _photo_of(entry, index, ordered).name))
        if str(entry.get("tag_visible")).strip().lower() == "true":
            look.visible = True
    look.visible = look.visible or bool(look.readings)
    return look
