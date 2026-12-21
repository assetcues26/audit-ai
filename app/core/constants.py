"""Fixed names and vocabularies used across the service."""

from __future__ import annotations

TAGGING = "tagging"
AUDIT = "audit"
SLOTS = (TAGGING, AUDIT)

PASS = "PASS"
REVIEW = "REVIEW"
FAIL = "FAIL"
_STATUS_RANK = {PASS: 0, REVIEW: 1, FAIL: 2}

# Check keys, in response order. `assetname` is in the response only when AssetName was sent.
CHECK_KEYS = (
    "tagnumber",
    "tagposition",
    "tagtamper",
    "assetmatch",
    "brandmodel",
    "assetcondition",
    "assetname",
    "recapture",
)
# Extra finalverdict_reason keys that are not checks.
REASON_CHECKS_INCOMPLETE = "checks_incomplete"
REASON_REUSED_PHOTO = "reused_photo"

# What one photo shows (the audit call says this for every photo).
SHOWS_ASSET = "asset"
SHOWS_TAG = "tag_label"
SHOWS_PACKAGING = "packaging"
SHOWS_NOTHING = "nothing"
SHOWS = (SHOWS_ASSET, SHOWS_TAG, SHOWS_PACKAGING, SHOWS_NOTHING)

# The three answers of a comparison question, and of the asset-name question.
ANSWERS = ("same", "different", "cannot_tell")
RECORD_ANSWERS = ("match", "mismatch", "cannot_tell")

# Condition vocabulary. `change` says how a damage item differs between tagging and audit.
GRADES = ("Excellent", "Good", "Fair", "Poor", "Bad")
SEVERITIES = ("minor", "moderate", "severe")
SEVERITY_RANK = {"minor": 0, "moderate": 1, "severe": 2}
CHANGES = ("new", "worsened", "unchanged", "repaired", "not_compared")
DAMAGE_TYPES = (
    "scratch", "dent", "crack", "chip", "rust", "stain", "tear",
    "broken_part", "missing_part", "discoloration", "other",
)

# Tag vocabulary.
LABEL_SAME = "same_label"
LABEL_REPLACED = "replaced"
LABEL_CANNOT_TELL = "cannot_tell"
TAMPER_SIGNS = {
    "re_stuck_or_misaligned": "re-stuck or misaligned",
    "old_label_outline": "outline of an old label",
    "label_over_label": "a label stuck over another label",
    "torn_or_cut_edges": "torn or cut edges",
    "overwritten_digits": "overwritten digits",
    "void_pattern_exposed": "tamper-evident VOID pattern exposed",
    "different_label_stock": "different label material or print",
}

# Recapture cues the prompt may name. Anything else the model
# writes is dropped, so a detection always rests on a named visual cue.
RECAPTURE_CUES = frozenset({
    "screen_bezel",
    "device_ui",
    "moire_pixel_grid",
    "screen_glow",
    "print_edge",
    "halftone_dots",
    "glossy_glare",
    "held_in_hand",
    "picture_in_scene",
    "second_timestamp",
})

# Keys removed from any model reply before it is used.
DANGEROUS_RESPONSE_KEYS = frozenset({
    "assetid", "assettaggingdetailid", "customerid", "companyid", "error", "success",
})


def worst_status(statuses) -> str:
    """FAIL beats REVIEW beats PASS. Unknown or None values are ignored."""
    worst = PASS
    for status in statuses:
        if status in _STATUS_RANK and _STATUS_RANK[status] > _STATUS_RANK[worst]:
            worst = status
    return worst


def photo_name(slot: str, number: int) -> str:
    """Human name of an uploaded photo, by upload order: "audit photo 2"."""
    return f"{slot} photo {number}"


def photo_label(slot: str, number: int) -> str:
    """Label shown to Gemini in front of a photo: "AUDIT PHOTO 2"."""
    return f"{slot.upper()} PHOTO {number}"


def photo_short_id(slot: str, number: int) -> str:
    """Short id used in logs only: "A2"."""
    return f"{'T' if slot == TAGGING else 'A'}{number}"
