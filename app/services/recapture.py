"""Optional calls: the screen-photo (recapture) check and the tag re-read.

Recapture runs only when RECAPTURE_DETECTION_ENABLED is on: one call per slot with
recapture.md, photos in order with no labels. A photo counts as recaptured only with
"recaptured": true, a confidence of at least RECAPTURE_MIN_CONFIDENCE and at least one named cue.

The tag re-read runs only when TAG_REREAD_ENABLED is on and the tag was not settled: one call per
slot, one photo each, with the tag_reread.md prompt.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from app.core import config
from app.core.constants import RECAPTURE_CUES, SLOTS
from app.prompts.loader import load_prompt
from app.services.gemini_client import GeminiResult, ImagePart, call_json
from app.utils.text import clean_str

RECAPTURE_MAX_OUTPUT_TOKENS = 1024
REREAD_MAX_OUTPUT_TOKENS = 512


@dataclass
class RecaptureOutcome:
    results: list[GeminiResult] = field(default_factory=list)
    flagged: list[dict] = field(default_factory=list)  # {"photo", "cues", "confidence", "reason"}
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _validate_recapture(data: dict) -> None:
    if not isinstance(data.get("photos"), list):
        raise ValueError("the reply has no 'photos' list")


def _confidence(value) -> float:
    try:
        return min(max(float(value), 0.0), 1.0)
    except (TypeError, ValueError):
        return 0.0


async def _recapture_slot(slot: str, photos) -> tuple[GeminiResult, list[dict]]:
    ordered = sorted(photos, key=lambda p: p.number)
    result = await call_json(
        f"recapture_{slot}", load_prompt("recapture.md"),
        [ImagePart("", p.jpeg) for p in ordered],
        max_output_tokens=RECAPTURE_MAX_OUTPUT_TOKENS, validate=_validate_recapture,
    )
    flagged = []
    if result.ok:
        for entry in result.data.get("photos") or []:
            if not isinstance(entry, dict):
                continue
            try:
                index = int(entry.get("index"))
            except (TypeError, ValueError):
                continue
            if not 1 <= index <= len(ordered):
                continue
            recaptured = entry.get("recaptured")
            recaptured = recaptured if isinstance(recaptured, bool) else str(recaptured).strip().lower() == "true"
            cues = [
                c for c in dict.fromkeys(str(x).strip().lower() for x in (entry.get("cues") or []))
                if c in RECAPTURE_CUES
            ]
            confidence = _confidence(entry.get("confidence"))
            if recaptured and cues and confidence >= config.RECAPTURE_MIN_CONFIDENCE:
                flagged.append({
                    "photo": ordered[index - 1],
                    "cues": cues,
                    "confidence": confidence,
                    "reason": clean_str(entry.get("reason"), 200),
                })
    return result, flagged


async def check_recapture(photos) -> RecaptureOutcome:
    outcome = RecaptureOutcome()
    jobs = []
    for slot in SLOTS:
        slot_photos = [p for p in photos if p.slot == slot and p.opened and not p.blank_reason]
        if slot_photos:
            jobs.append(_recapture_slot(slot, slot_photos))
    for result, flagged in await asyncio.gather(*jobs):
        outcome.results.append(result)
        if result.ok:
            outcome.flagged.extend(flagged)
        else:
            outcome.errors.append(f"{result.label}: {result.error}")
    return outcome


def _validate_reread(data: dict) -> None:
    if not isinstance(data.get("labels"), (list, dict)):
        raise ValueError("the reply has no 'labels' list")


async def reread_tag(photo) -> tuple[GeminiResult, list[str]]:
    """Read the asset numbers on one photo again. Returns (result, numbers)."""
    result = await call_json(
        f"tag_reread_{photo.slot}", load_prompt("tag_reread.md"), [ImagePart("", photo.jpeg)],
        max_output_tokens=REREAD_MAX_OUTPUT_TOKENS, validate=_validate_reread,
    )
    numbers = []
    if result.ok:
        labels = result.data.get("labels")
        labels = [labels] if isinstance(labels, dict) else labels
        for label in labels or []:
            if isinstance(label, dict):
                number = clean_str(label.get("number"), 40)
                if number and number.upper() != "UNREADABLE":
                    numbers.append(number.replace(" ", ""))
    return result, numbers
