"""The audit request: parsed from JSON (base64 strings) or form-data (files), same result.

Keys are case-insensitive and ignore "_" and "-": TaggingImages, taggingimages and
tagging_images are the same key.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field

from app.core import config
from app.core.constants import AUDIT, TAGGING
from app.core.exceptions import RequestError

# The longest text kept from the two free-text fields.
ASSET_NAME_MAX_CHARS = 200
ASSET_DESCRIPTION_MAX_CHARS = 600


@dataclass
class RawPhoto:
    slot: str
    number: int
    data: bytes | None
    error: str | None = None  # the upload could not be read at all


@dataclass
class AuditRequest:
    customer_id: object = None  # returned as sent and written to the logs; no rule uses it
    asset_name: str | None = None
    asset_description: str | None = None
    tag_number: str | None = None
    tagging: list[RawPhoto] = field(default_factory=list)
    audit: list[RawPhoto] = field(default_factory=list)


# Any other key is ignored.
_KEYS = {
    "customerid": "customer_id",
    "assetname": "asset_name",
    "assetdescription": "asset_description",
    "tagnumber": "tag_number",
    "taggingimages": TAGGING,
    "auditimages": AUDIT,
}


def photo_limit(slot: str) -> int:
    """The most photos a slot takes."""
    return config.MAX_TAGGING_IMAGES if slot == TAGGING else config.MAX_AUDIT_IMAGES


def normalize_key(key) -> str:
    return str(key).strip().lower().replace("_", "").replace("-", "")


def decode_base64_image(value) -> tuple[bytes | None, str | None]:
    """Decode one base64 photo (a "data:image/...;base64," prefix is allowed)."""
    if not isinstance(value, str) or not value.strip():
        return None, "empty"
    text = value.strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    max_b64 = config.MAX_IMAGE_MB * 1024 * 1024 * 4 // 3 + 4
    if len(text) > max_b64:
        return None, f"larger than {config.MAX_IMAGE_MB} MB"
    try:
        return base64.b64decode("".join(text.split()), validate=False), None
    except (binascii.Error, ValueError):
        return None, "not valid base64"


def photo_count_words(slot: str) -> str:
    """How many photos a slot takes, in words: "1 or 2", "1 to 3"."""
    limit = photo_limit(slot)
    if limit == 1:
        return "1"
    return f"1 or {limit}" if limit == 2 else f"1 to {limit}"


def _check_counts(req: AuditRequest) -> None:
    for slot, photos in ((TAGGING, req.tagging), (AUDIT, req.audit)):
        limit = photo_limit(slot)
        when = "at tagging time" if slot == TAGGING else "at audit time"
        if not photos:
            raise RequestError(
                f"No {slot} images uploaded. Upload {photo_count_words(slot)} photos taken {when}."
            )
        if len(photos) > limit:
            raise RequestError(
                f"Too many {slot} images: {len(photos)} uploaded, the limit is {limit}."
            )


def _clean_text(value, max_chars: int | None = None) -> str | None:
    """A text field, on one line; None when it is missing, empty or not plain text."""
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    return text[:max_chars].rstrip() if max_chars else text


def _clean_customer_id(value):
    """CustomerId as sent: a number stays a number, text is trimmed, anything else is dropped."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    return _clean_text(value, 100)


def _set_field(req: AuditRequest, name: str, value) -> None:
    if name == "tag_number":
        req.tag_number = _clean_text(value, 60)
    elif name == "asset_name":
        req.asset_name = _clean_text(value, ASSET_NAME_MAX_CHARS)
    elif name == "asset_description":
        req.asset_description = _clean_text(value, ASSET_DESCRIPTION_MAX_CHARS)
    elif name == "customer_id":
        req.customer_id = _clean_customer_id(value)


def parse_json_body(body) -> AuditRequest:
    if not isinstance(body, dict):
        raise RequestError("The request body must be a JSON object.")
    req = AuditRequest()
    for key, value in body.items():
        name = _KEYS.get(normalize_key(key))
        if name is None:
            continue
        if name in (TAGGING, AUDIT):
            items = value if isinstance(value, list) else ([value] if value else [])
            photos = []
            for number, item in enumerate(items, start=1):
                data, error = decode_base64_image(item)
                photos.append(RawPhoto(name, number, data, error))
            setattr(req, name, photos)
        else:
            _set_field(req, name, value)
    _check_counts(req)
    return req


async def parse_form(form) -> AuditRequest:
    """Form-data: photos as File fields (repeat the key per photo) or as base64 text fields."""
    req = AuditRequest()
    collected: dict[str, list] = {TAGGING: [], AUDIT: []}
    for key, value in form.multi_items():
        name = _KEYS.get(normalize_key(key))
        if name is None:
            continue
        if name in (TAGGING, AUDIT):
            collected[name].append(value)
        elif not hasattr(value, "read"):  # a text field (an uploaded file is not a text value)
            _set_field(req, name, value)
    for slot, values in collected.items():
        photos = []
        for number, value in enumerate(values, start=1):
            if hasattr(value, "read"):  # an uploaded file
                data = await value.read()
                if not data:
                    photos.append(RawPhoto(slot, number, None, "empty file"))
                elif len(data) > config.MAX_IMAGE_MB * 1024 * 1024:
                    photos.append(RawPhoto(slot, number, None, f"larger than {config.MAX_IMAGE_MB} MB"))
                else:
                    photos.append(RawPhoto(slot, number, data))
            else:  # a base64 text field
                data, error = decode_base64_image(value)
                photos.append(RawPhoto(slot, number, data, error))
        setattr(req, slot, photos)
    _check_counts(req)
    return req
