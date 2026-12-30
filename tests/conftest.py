"""Shared test setup: fake Gemini, fake zxing, generated photos. No API key or network needed."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import zlib
from io import BytesIO

# Must be set before any app module is imported: a developer's .env never changes test results.
os.environ["AUDIT_SKIP_DOTENV"] = "1"

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from app.core import config  # noqa: E402
from app.services import barcode_scan, gemini_client  # noqa: E402


def png_header(width: int, height: int) -> bytes:
    """The start of a PNG of this size, without the picture itself: a few bytes, so a test needs no memory."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"") + chunk(b"IEND", b"")


def make_photo(size=(640, 480), seed: int | None = None, color=None, shapes_seed: int | None = None) -> bytes:
    """A JPEG photo. Random noise by default (every call is a different picture).

    shapes_seed draws seeded coloured rectangles instead: a picture with real structure, whose
    fingerprint survives re-saving the way a real photo's does.
    """
    if shapes_seed is not None:
        import random

        from PIL import ImageDraw

        rnd = random.Random(shapes_seed)
        image = Image.new("RGB", size, (rnd.randint(0, 255), rnd.randint(0, 255), rnd.randint(0, 255)))
        draw = ImageDraw.Draw(image)
        for _ in range(12):
            x0, y0 = rnd.randint(0, size[0] - 40), rnd.randint(0, size[1] - 40)
            x1, y1 = rnd.randint(x0 + 20, size[0]), rnd.randint(y0 + 20, size[1])
            draw.rectangle((x0, y0, x1, y1), fill=(rnd.randint(0, 255), rnd.randint(0, 255), rnd.randint(0, 255)))
    elif color is not None:
        image = Image.new("RGB", size, color)
    else:
        rnd = os.urandom(size[0] * size[1] * 3) if seed is None else bytes(
            (i * 7 + seed * 131) % 256 for i in range(size[0] * size[1] * 3)
        )
        image = Image.frombytes("RGB", size, rnd)
    out = BytesIO()
    image.save(out, format="JPEG", quality=85)
    return out.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class FakeGemini:
    """Replies by call label. A reply may be a dict, a raw string, an Exception, a callable
    taking the parts, or a list (one item per attempt)."""

    def __init__(self):
        self.replies: dict[str, object] = {}
        self.calls: list[dict] = []
        self.audit_text = "{}"  # the last reply of the audit call

    async def generate(self, label, model, parts, max_output_tokens, media_resolution=None, timeout_sec=None):
        attempt = sum(1 for c in self.calls if c["label"] == label)
        images = [p for p in parts if isinstance(p, gemini_client.ImagePart)]
        self.calls.append({
            "label": label,
            "media_resolution": media_resolution,
            "timeout_sec": timeout_sec,
            "max_output_tokens": max_output_tokens,
            "parts": parts,
            "image_labels": [p.label for p in images],
            "text": "\n".join(str(p) for p in parts if not isinstance(p, gemini_client.ImagePart)),
        })
        reply = self.replies.get(label)
        if reply is None and label.startswith("tag_confirm_"):
            reply = self._confirming(label.rsplit("_", 1)[1])
        if isinstance(reply, list):
            reply = reply[min(attempt, len(reply) - 1)]
        if callable(reply) and not isinstance(reply, Exception):
            reply = reply(parts)
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            raise AssertionError(f"unexpected Gemini call: {label}")
        text = reply if isinstance(reply, str) else json.dumps(reply)
        if label == "audit":
            self.audit_text = text
        return text, {"input_tokens": 1000, "output_tokens": 100}

    def _confirming(self, slot) -> dict:
        """The tag confirmation call reads what the audit call read, unless a test sets its reply."""
        read = [p["tag_number"] for p in json.loads(self.audit_text)["photos"] if p["photo"].startswith(slot.upper())]
        return {"photos": [
            {"photo": f"PHOTO {i}", "tag_visible": bool(n), "numbers": [n] if n and n != "UNREADABLE" else []}
            for i, n in enumerate(read, start=1)
        ]}

    def calls_for(self, label):
        return [c for c in self.calls if c["label"] == label]


@pytest.fixture
def fake_gemini(monkeypatch):
    fake = FakeGemini()
    monkeypatch.setattr(gemini_client, "_generate", fake.generate)
    gemini_client.reset_limits_for_tests()
    return fake


class FakeScan:
    """zxing results by photo bytes."""

    def __init__(self):
        self.codes: dict[str, list[str]] = {}
        self.enlarged: dict[str, list[str]] = {}  # found only by the second scan
        self.enlarged_calls = 0

    def set(self, photo_bytes: bytes, *values: str):
        self.codes[hashlib.sha256(photo_bytes).hexdigest()] = list(values)

    def scan(self, raw, *, ladder=False, deadline=None):
        if ladder:
            return []
        values = self.codes.get(hashlib.sha256(raw).hexdigest(), [])
        return [{"value": v, "format": "QRCODE"} for v in values]

    def set_enlarged(self, photo_bytes: bytes, *values: str):
        self.enlarged[hashlib.sha256(photo_bytes).hexdigest()] = list(values)

    def scan_enlarged(self, raw):
        self.enlarged_calls += 1
        return [{"value": v, "format": "QRCODE"} for v in self.enlarged.get(hashlib.sha256(raw).hexdigest(), [])]


@pytest.fixture
def fake_scan(monkeypatch):
    fake = FakeScan()
    monkeypatch.setattr(barcode_scan, "scan_bytes", fake.scan)
    monkeypatch.setattr(barcode_scan, "scan_enlarged", fake.scan_enlarged)
    return fake


@pytest.fixture(autouse=True)
def _quiet_settings(monkeypatch):
    monkeypatch.setattr(config, "AUDIT_DEBUG_FILE_ENABLED", False)
    monkeypatch.setattr(config, "TAG_REREAD_ENABLED", False)
    monkeypatch.setattr(config, "RECAPTURE_DETECTION_ENABLED", False)
    monkeypatch.setattr(config, "RECAPTURE_ENFORCE", False)
    monkeypatch.setattr(config, "BARCODE_DECODE_ENHANCE_ENABLED", False)
    monkeypatch.setattr(config, "CONDITION_DETAIL_LEVEL", "trimmed")
    monkeypatch.setattr(config, "CONDITION_FAIL_SEVERITY", "moderate")
    monkeypatch.setattr(config, "GEMINI_FINAL_MESSAGE_ENABLED", False)
    monkeypatch.setattr(config, "PHOTO_MEDIA_RESOLUTION", "HIGH")
    monkeypatch.setattr(config, "GEMINI_MAX_ATTEMPTS", 3)

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(gemini_client, "_sleep", _no_sleep)


# --- canned replies of the audit call ---------------------------------------------------------
CUPBOARD = "grey steel cupboard"
TAG = "1000856200"
POSITION = "on the front of the left door, in the top-left corner"
SAME_ASSET_REASON = (
    "The tagging photos and the audit photos show the same grey steel cupboard, "
    "with the same dent on the right door."
)


def photo_entry(label, shows="asset", obj=CUPBOARD, colour="grey", tag=None, blurred=None):
    """One entry of the reply's "photos" list. tag: the number read in it, "UNREADABLE", or None.
    blurred: the "blurred" answer; left out of the entry when None (it then counts as not blurred)."""
    entry = {"photo": label, "shows": shows, "object": obj, "colour": colour, "tag_number": tag}
    if blurred is not None:
        entry["blurred"] = blurred
    return entry


def side(**over):
    """The "tagging" or the "audit" object of the reply."""
    out = {
        "asset_visible": True, "asset": "grey steel 2-door cupboard", "colour": "grey", "brand": "GODREJ",
        "serial_number": None, "other_objects": [],
        "tag_visible": True, "tag_position": POSITION, "label_condition": "intact",
        "grade": "Good", "condition_score": 8, "summary": "Good condition, light scuffs on the doors.",
    }
    out.update(over)
    return out


def compared(**over):
    """The "comparison" object of the reply."""
    out = {
        "same_asset_reason": SAME_ASSET_REASON,
        "same_colour": "same", "same_asset": "same", "same_brand": "same",
        "tamper_reason": "The label looks the same at both times, with no sign of interference.",
        "label": "same_label", "tamper_signs": [],
        "position_reason": "At tagging and at audit the tag is on the front of the left door, in the top-left corner.",
        "position_change": "unchanged",
        "damage_items": [],
    }
    out.update(over)
    return out


def damage(location, dtype, severity, change, description=None):
    return {"location": location, "type": dtype, "severity": severity, "change": change, "description": description}


def audit_reply(photos, *, tagging=None, audit=None, record=None, **comparison):
    """A whole reply of the audit call. tagging / audit: fields to change in that time's object;
    any other keyword changes a field of "comparison"."""
    reply = {
        "photos": photos,
        "tagging": side(**(tagging or {})),
        "audit": side(**(audit or {})),
        "comparison": compared(**comparison),
    }
    if record is not None:
        reply["record"] = record
    return reply
