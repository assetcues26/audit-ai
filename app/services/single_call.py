"""The audit call: ONE Gemini call for the whole audit.

It gets every photo that could be opened and is not blank, each with its label, tagging photos
first, and one prompt (audit.md). The reply has three parts, written in this order:
- "photos": what each photo shows on its own, the tag number printed in it, and whether the
  photo is blurred;
- "tagging" and "audit": the asset, the tag and the condition at each time, each on its own;
- "comparison": the two times compared.
Describing before comparing keeps Gemini from copying an answer of one time onto the other.

Gemini is never told the registered tag number. The asset name (and description) is added only
when AssetName was sent, as one more question at the end of the prompt ("record"); the rest of
the prompt is the same for every audit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core import config
from app.core.constants import (
    ANSWERS, AUDIT, CHANGES, DAMAGE_TYPES, GRADES, LABEL_CANNOT_TELL, LABEL_REPLACED, LABEL_SAME,
    RECORD_ANSWERS, SEVERITIES, SHOWS, SLOTS, TAGGING, TAMPER_SIGNS,
)
from app.prompts.loader import load_prompt
from app.services.gemini_client import GeminiResult, ImagePart, call_json
from app.utils.text import clean_str

AUDIT_MAX_OUTPUT_TOKENS = 7168
AUDIT_FULL_MAX_OUTPUT_TOKENS = 8192  # GEMINI_MAX_OUTPUT_TOKENS caps every call at this by default

RECORD_START = "=== ASSET RECORD START ==="
RECORD_END = "=== ASSET RECORD END ==="
# What a listed photo of another object is called when Gemini did not name the object.
UNNAMED_OBJECT = "another object"

# An asset whose name says it IS a box, carton or packaging item: a photo of a box is then a photo
# of the asset. Checked on the asset name only; a description may mention a box in passing.
_PACKAGING_IS_THE_ASSET_RE = re.compile(
    r"\b(?:box|boxes|boxed|carton|cartons|crate|crates|packaging|packing|package|packages)\b", re.I
)
_PHOTO_LABEL_RE = re.compile(r"\b(TAGGING|AUDIT) PHOTO (\d+)\b")
_SHOWS_ALIASES = {
    "tag": "tag_label", "tag_closeup": "tag_label", "tag_close_up": "tag_label", "label": "tag_label",
    "box": "packaging", "box_only": "packaging", "package": "packaging",
    "empty": "nothing", "none": "nothing", "unusable": "nothing",
    "whole_asset": "asset", "part_of_asset": "asset", "object": "asset",
}
_FULL_SLOT_FIELDS = (
    "cosmetic_condition", "structural_condition", "functional_status", "cleanliness",
    "wear_level", "usability", "repair_recommendation", "estimated_remaining_life",
)
_FULL_DAMAGE_FIELDS = ("detail", "repair_needed", "repair_urgency")


@dataclass
class AuditCallOutcome:
    result: GeminiResult | None = None  # None when no photo could be sent
    reply: dict | None = None  # the normalized reply; None when the call failed or did not run

    @property
    def ok(self) -> bool:
        return self.result is not None and self.result.ok


# --- the prompt -------------------------------------------------------------------------------
def asset_is_packaging(asset_name: str | None) -> bool:
    """True when the registered asset name says the asset itself is a box or packaging item."""
    return bool(asset_name and _PACKAGING_IS_THE_ASSET_RE.search(asset_name))


def _record_line(value: str | None) -> str | None:
    """One line of the asset record as it goes into the prompt: plain text on one line, with
    nothing that could be taken for the record's marker lines."""
    if not value:
        return None
    text = " ".join(str(value).split())
    text = re.sub(r"={2,}", "=", text)
    return text or None


def build_prompt(req) -> str:
    """The prompt of the audit call. Without AssetName it is the same text for every audit."""
    prompt = load_prompt("audit.md")
    if config.condition_full():
        prompt += "\n\n" + load_prompt("audit_full.md")
    name = _record_line(getattr(req, "asset_name", None))
    if name:
        if asset_is_packaging(name):
            prompt += "\n\n" + load_prompt("audit_packaging_asset.md")
        lines = [f"Asset name: {name}"]
        description = _record_line(getattr(req, "asset_description", None))
        if description:
            lines.append(f"Asset description: {description}")
        prompt += "\n\n" + load_prompt("audit_record.md") + "\n\n" + "\n".join([RECORD_START, *lines, RECORD_END])
    return prompt


# --- the reply --------------------------------------------------------------------------------
def normalize_label(value) -> str:
    text = re.sub(r"[^A-Za-z0-9 ]", " ", str(value or "")).upper()
    return " ".join(text.split())


def _bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("true", "yes", "1")


def _shows(value) -> str | None:
    key = re.sub(r"[^a-z_]", "", str(value or "").strip().lower().replace(" ", "_").replace("-", "_"))
    key = _SHOWS_ALIASES.get(key, key)
    return key if key in SHOWS else None


def _answer(value, allowed, default=None):
    text = str(value or "").strip().lower().replace(" ", "_")
    return text if text in allowed else default


def _grade(value) -> str | None:
    text = str(value or "").strip().capitalize()
    return text if text in GRADES else None


def _score(value) -> int | None:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):  # OverflowError: a number too large to be a score
        return None
    return min(max(number, 1), 10)


def _sentence(value, max_len: int = 300) -> str | None:
    """A sentence Gemini wrote for the end user, with photo labels turned into plain names."""
    text = clean_str(value, max_len)
    if not text:
        return None
    return _PHOTO_LABEL_RE.sub(lambda m: f"{m.group(1).lower()} photo {m.group(2)}", text)


def _tag_number(value) -> str | None:
    """A tag number as read from one photo: the number, "UNREADABLE", or None (no tag in it)."""
    text = clean_str(value, 40)
    if not text:
        return None
    text = text.replace(" ", "")
    return "UNREADABLE" if text.upper() == "UNREADABLE" else text


def _validate(with_record: bool):
    def check(data: dict) -> None:
        if not isinstance(data.get("photos"), list) or not data["photos"]:
            raise ValueError("the reply has no 'photos' list")
        for part in (TAGGING, AUDIT, "comparison"):
            if not isinstance(data.get(part), dict):
                raise ValueError(f"the reply has no '{part}' object")
        if with_record and not isinstance(data.get("record"), dict):
            raise ValueError("the reply has no 'record' object")

    return check


def normalize_reply(data: dict, photos, *, full: bool, with_record: bool) -> dict:
    """Turn Gemini's reply into the fixed shape the verdict reads. Unknown values become safe
    defaults ("cannot_tell", None, []), never a guess. Each photo's own answers are stored on
    `photo.seen`."""
    by_label = {normalize_label(p.label): p for p in photos}
    for entry in data.get("photos") or []:
        if not isinstance(entry, dict):
            continue
        photo = by_label.get(normalize_label(entry.get("photo")))
        if photo is None:
            continue
        photo.seen = {
            "shows": _shows(entry.get("shows")),
            "object": clean_str(entry.get("object"), 60),
            "colour": clean_str(entry.get("colour") or entry.get("color"), 40),
            "tag_number": _tag_number(entry.get("tag_number")),
            "blurred": _bool(entry.get("blurred")),  # no answer = not blurred
        }

    def side(slot):
        raw = data.get(slot) if isinstance(data.get(slot), dict) else {}
        others = []
        raw_others = raw.get("other_objects")
        # Anything but a list (true, a number, one object) counts as no other objects.
        for item in raw_others if isinstance(raw_others, list) else []:
            if not isinstance(item, dict):
                continue
            photo = by_label.get(normalize_label(item.get("photo")))
            if photo is not None and photo.slot == slot and not any(photo is o["photo"] for o in others):
                others.append({"photo": photo, "object": clean_str(item.get("object"), 60) or UNNAMED_OBJECT})
        out = {
            "asset_visible": _bool(raw.get("asset_visible")),
            "asset": clean_str(raw.get("asset"), 80),
            "colour": clean_str(raw.get("colour") or raw.get("color"), 40),
            "brand": clean_str(raw.get("brand"), 80),
            "serial_number": clean_str(raw.get("serial_number"), 40),
            "other_objects": others,
            "tag_visible": _bool(raw.get("tag_visible")),
            "tag_position": clean_str(raw.get("tag_position"), 160),
            "label_condition": clean_str(raw.get("label_condition"), 80),
            "grade": _grade(raw.get("grade")),
            "condition_score": _score(raw.get("condition_score")),
            "summary": clean_str(raw.get("summary"), 300),
        }
        if full:
            for key in _FULL_SLOT_FIELDS:
                out[key] = clean_str(raw.get(key), 120)
            parts = raw.get("missing_parts")
            out["missing_parts"] = [clean_str(x, 60) for x in parts if clean_str(x, 60)] if isinstance(parts, list) else []
        return out

    comparison = data.get("comparison") if isinstance(data.get("comparison"), dict) else {}

    def compared(key):
        """A comparison answer; also found when Gemini wrote it beside "comparison"."""
        return comparison.get(key) if key in comparison else data.get(key)

    label = str(compared("label") or "").strip().lower()
    if label not in (LABEL_SAME, LABEL_REPLACED, LABEL_CANNOT_TELL):
        label = LABEL_CANNOT_TELL
    signs = []
    raw_signs = compared("tamper_signs")
    for sign in raw_signs if isinstance(raw_signs, list) else []:
        key = str(sign).strip().lower()
        if key in TAMPER_SIGNS and key not in signs:
            signs.append(key)

    items = []
    raw_items = compared("damage_items")
    for raw in raw_items if isinstance(raw_items, list) else []:
        if not isinstance(raw, dict):
            continue
        severity = str(raw.get("severity") or "").strip().lower()
        change = str(raw.get("change") or "").strip().lower()
        dtype = str(raw.get("type") or "").strip().lower().replace(" ", "_")
        item = {
            "location": clean_str(raw.get("location"), 80) or "unspecified location",
            "type": dtype if dtype in DAMAGE_TYPES else "other",
            "severity": severity if severity in SEVERITIES else "minor",
            "change": change if change in CHANGES else "not_compared",
            "description": _sentence(raw.get("description"), 160),
        }
        if full:
            for key in _FULL_DAMAGE_FIELDS:
                item[key] = clean_str(raw.get(key), 120)
            item["affects_function"] = _bool(raw.get("affects_function"))
        items.append(item)

    record = None
    if with_record:
        raw = data.get("record") if isinstance(data.get("record"), dict) else {}
        record = {
            TAGGING: _answer(raw.get(TAGGING), RECORD_ANSWERS, "cannot_tell"),
            AUDIT: _answer(raw.get(AUDIT), RECORD_ANSWERS, "cannot_tell"),
            "reason": _sentence(raw.get("reason")),
        }

    return {
        TAGGING: side(TAGGING),
        AUDIT: side(AUDIT),
        "same_asset": _answer(compared("same_asset"), ANSWERS, "cannot_tell"),
        "same_asset_reason": _sentence(compared("same_asset_reason")),
        "same_colour": _answer(compared("same_colour") or compared("same_color"), ANSWERS),
        "same_brand": _answer(compared("same_brand"), ANSWERS),
        "label": label,
        "tamper_signs": signs,
        "tamper_reason": _sentence(compared("tamper_reason")),
        "position_change": _answer(
            compared("position_change"), ("unchanged", "moved", "shifted", "cannot_tell"), "cannot_tell"
        ),
        "position_reason": _sentence(compared("position_reason")),
        "damage_items": items[:30],
        "record": record,
    }


# --- the call ---------------------------------------------------------------------------------
async def run_audit_call(req, photos) -> AuditCallOutcome:
    """Send every given photo once (tagging photos first) and normalize the reply."""
    full = config.condition_full()
    with_record = bool(getattr(req, "asset_name", None))
    ordered = sorted(photos, key=lambda p: (SLOTS.index(p.slot), p.number))
    result = await call_json(
        "audit", build_prompt(req), [ImagePart(p.label, p.jpeg) for p in ordered],
        max_output_tokens=AUDIT_FULL_MAX_OUTPUT_TOKENS if full else AUDIT_MAX_OUTPUT_TOKENS,
        validate=_validate(with_record),
        media_resolution=config.PHOTO_MEDIA_RESOLUTION,
        timeout_sec=config.AUDIT_CALL_TIMEOUT_SEC,
    )
    outcome = AuditCallOutcome(result=result)
    if result.ok:
        outcome.reply = normalize_reply(result.data, photos, full=full, with_record=with_record)
    return outcome
