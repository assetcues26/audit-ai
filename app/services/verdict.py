"""Verdict (code only): every check's status, then finalverdict, finalverdict_reason and msg.

Rules (docs/AUDIT_LOGIC.md):
- FAIL when something is wrong, or the photos lack what the audit needs: no tag at audit, no asset, only
  the packaging box, two different tag numbers or two different objects in one slot.
- No tag in the tagging photos: some assets have none when they are tagged. The tag checks are not made
  (status null, no error), and the other checks decide.
- REVIEW only for a near-miss tag read, a tag with two numbers of which only one could be compared,
  a tagging tag that cannot be read, tagging photos that do
  not show the asset or the tag's place, tagging photos too blurred to show the tag or to compare
  the condition, a tag at another spot on the same part of the asset, and a comparison Gemini could
  not make.
- A tag number that was read and not scanned passes only when the photos of that time alone show it
  too (`AuditContext.looks`, services/tag_confirm.py).
- A Gemini processing error is never a verdict: the check's status is null, finalverdict is FAIL
  with checks_incomplete, and msg says it is a processing issue.
- A different asset in the audit photos fails every check that compares the two, with the one
  sentence that says so.
- The tagging photos come from the tagging record and cannot be retaken: a message about them
  never asks for a new upload.
- A time whose photos are all black or blank: no Gemini call was made, nothing can be compared,
  and every check fails with one sentence (`_blank_checks`).

The tag checks (`_tagnumber`, `_tagposition`, `_tagtamper`) and the asset checks (`_asset_checks`)
are kept apart, so one group can later be switched off without touching the other.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from app.core import config
from app.core.constants import (
    AUDIT, CHECK_KEYS, FAIL, LABEL_REPLACED, LABEL_SAME, PASS, REASON_CHECKS_INCOMPLETE,
    REASON_REUSED_PHOTO, REVIEW, SEVERITY_RANK, SHOWS_ASSET, SHOWS_NOTHING, SHOWS_PACKAGING,
    TAGGING, TAMPER_SIGNS, worst_status,
)
from app.services.single_call import UNNAMED_OBJECT, asset_is_packaging
from app.services.tag_logic import (
    DECODE, NO_AUDIT_TAG, NO_TAG_SHOWN, NO_TAGGING_TAG, VISION, TagReading, decide_tag_number,
    different_maker_codes, edit_distance, is_tag_like, maker_codes, numbers_match, reading_source,
)
from app.utils.text import as_sentence, join_sentences, sanitize_output

logger = logging.getLogger("audit")

TAGGING_RECORD = "The tagging record of this asset needs to be corrected."
NO_AUDIT_ASSET = "The audit photos do not show the asset itself. Upload a photo of the asset."
NO_TAGGING_ASSET = "The tagging photos do not show the asset itself, so it could not be compared."
AUDIT_BOX_ONLY = (
    "The audit photos show only the packaging box, not the asset itself. Upload photos of the asset itself."
)
TAGGING_BOX_ONLY = (
    "The tagging photos show only the packaging box, not the asset itself, so the asset could not be compared. "
    + TAGGING_RECORD
)
DIFFERENT_ASSET = "The audit photos show a different asset from the tagging photos."
# Every photo that shows the asset at one time is blurred (docs/AUDIT_LOGIC.md section 10). The
# auditor can retake the audit photos, so that sentence asks for it; the tagging photos cannot be
# retaken.
BLURRED_AUDIT = (
    "The audit photos are blurred, so the condition of the asset could not be checked. "
    "Upload clear photos of the asset."
)
BLURRED_TAGGING = (
    "The tagging photos are blurred, so the condition at tagging could not be compared with the condition at audit."
)
# No tag was seen at audit, but an audit photo is blurred: the tag may be in that photo (section 6).
BLURRED_AUDIT_TAG = "The tag could not be seen clearly because {photos} blurred. Upload a clear close-up of the tag."
INCOMPLETE ="The {what} could not be completed. This is a processing issue, not a problem with the uploaded photos."
# A time whose photos are all black or blank (docs/AUDIT_LOGIC.md section 4): every check gives one
# of these sentences.
BLANK_TAGGING = "The tagging photos are black or blank, so nothing can be seen in them. " + TAGGING_RECORD
BLANK_AUDIT = "The audit photos are black or blank. Upload new photos of the asset."
BLANK_BOTH = (
    "The audit photos are black or blank. Upload new photos of the asset. The tagging photos are black or "
    "blank too, so the tagging record of this asset also needs to be corrected."
)
BLANK_SHOWN = "Black or blank"

# The scanned codes of the manufacturer label differ (section 8). It never says "serial number": a scan
# cannot tell a serial number from another code. No apostrophe: the output rules remove it.
MAKER_CODE_DIFFERS = (
    "The manufacturer label shows a different code: {tagging} in the tagging photos and {audit} in the "
    "audit photos. Please check that it is the same asset."
)

# Serial numbers: both must have at least this many letters and digits to be compared, and they
# conflict when at least this many characters differ (fewer is treated as a misread).
SERIAL_MIN_CHARS = 5
SERIAL_CONFLICT_CHARS = 3

_PLACE_WORDS = (
    "on", "at", "in", "inside", "under", "underneath", "beneath", "behind", "beside", "near",
    "above", "below", "next", "across", "along", "around", "between", "over",
)


@dataclass
class AuditContext:
    req: object
    photos: list
    result: object = None  # GeminiResult of the audit call, or None when it did not run
    reply: dict | None = None  # the normalized reply of the audit call
    recapture: object = None  # RecaptureOutcome, or None when the recapture check is off
    reused: list = field(default_factory=list)
    repeated: list = field(default_factory=list)  # the same photo twice in one time: a note only
    reread: dict = field(default_factory=dict)  # slot -> [TagReading]
    looks: dict = field(default_factory=dict)  # slot -> TagLook, when the tag confirmation call ran
    tag_decision: object = None
    # The times whose photos are all black or blank. When any is listed, no Gemini call was made.
    blank_slots: list = field(default_factory=list)


# --- small text helpers -----------------------------------------------------------------------
def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _article(obj: str | None) -> str:
    obj = (obj or "an object").strip()
    if obj.lower().startswith(("a ", "an ", "the ", "another ")):
        return obj
    return ("an " if obj[:1].lower() in "aeiou" else "a ") + obj


def _and(items: list[str]) -> str:
    """ "a", "a and b", "a, b and c"."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _at(position: str) -> str:
    """A tag position as it reads inside a sentence: "on the underside of the laptop, near ...".

    Gemini is asked to start the position with a place word; when it did not, "on" is added.
    """
    text = " ".join(str(position).split()).rstrip(".")
    if text.split(" ", 1)[0].lower() in _PLACE_WORDS:
        return text[:1].lower() + text[1:]
    if not re.match(r"(?:the|a|an)\s", text, flags=re.IGNORECASE):
        text = "the " + (text[:1].lower() + text[1:] if text[1:2].islower() else text)
    else:
        text = text[:1].lower() + text[1:]
    return "on " + text


def _check(status, tagging, audit, reason, **extra) -> dict:
    out = {"status": status}
    out.update(extra)
    out.update({"tagging": tagging, "audit": audit, "reason": as_sentence(reason)})
    return out


def _incomplete_check(what: str, **extra) -> dict:
    return _check(None, None, None, INCOMPLETE.format(what=what), **extra)


def _call_failed(ctx) -> bool:
    return ctx.result is not None and not ctx.result.ok


# --- tag readings -----------------------------------------------------------------------------
def _gemini_saw_tag(ctx: AuditContext, slot: str) -> bool:
    """The audit call saw a tag in a slot, or read a number there."""
    if ctx.reply and ctx.reply[slot]["tag_visible"]:
        return True
    return any(p.slot == slot and (p.seen or {}).get("tag_number") for p in ctx.photos)


def _all_blurred(ctx: AuditContext, slot: str) -> bool:
    sent = [p for p in ctx.photos if p.slot == slot and p.sendable]
    return bool(sent) and all((p.seen or {}).get("blurred") for p in sent)


def _only_other_barcodes(ctx: AuditContext) -> bool:
    """True when Gemini saw no tag in the tagging photos. A code that was scanned there is then another
    barcode (of the shop or the maker), not the tag of the asset (docs/AUDIT_LOGIC.md section 6).

    Not when the audit call gave no answer, or when every tagging photo is blurred: then the scan can
    have found a tag that Gemini could not see.
    """
    return bool(ctx.reply) and not _gemini_saw_tag(ctx, TAGGING) and not _all_blurred(ctx, TAGGING)


def slot_readings(ctx: AuditContext, slot: str) -> list[TagReading]:
    """Every tag number found for a slot: zxing decodes of its photos, then Gemini's reads."""
    look = ctx.looks.get(slot)
    dropped = look is not None and look.result.ok and not look.confirmed
    if dropped and not look.readings:
        # No tag number can be read in these photos. A code that was scanned in them was already set
        # aside as another code (a maker's barcode): it does not take the place of the tag.
        return []
    reads: list[TagReading] = []
    photos = [p for p in ctx.photos if p.slot == slot]
    for p in photos:
        for code in p.codes:
            reads.append(TagReading(code["value"], DECODE, p.name, qr=code["format"] == "QRCODE"))
    if slot == TAGGING and _only_other_barcodes(ctx):
        # The registered number is the tag, also when Gemini missed it.
        registered = getattr(ctx.req, "tag_number", None)
        reads = [r for r in reads if r.matches_registered(registered)]
    for p in photos:
        number = (p.seen or {}).get("tag_number")
        if number and number != "UNREADABLE":
            reads.append(TagReading(number, VISION, p.name))
    reads.extend(ctx.reread.get(slot, []))
    if dropped:
        reads.extend(look.readings)
    return reads


def drop_tag_answers(ctx: AuditContext, slot: str) -> None:
    """The photos of a slot alone do not show the tag number that the audit call wrote for them: its
    answers about the tag at that time are not used (docs/AUDIT_LOGIC.md section 6).

    When no tag can be seen in the audit photos at all, its place and its label are dropped too. A
    tagging tag counts as visible but not readable, which is a REVIEW: the audit call did see a tag
    there, and those photos cannot be retaken.
    """
    visible = ctx.looks[slot].visible or slot == TAGGING
    for p in ctx.photos:
        if p.slot == slot and p.seen and p.seen.get("tag_number"):
            p.seen["tag_number"] = "UNREADABLE" if visible else None
    side = ctx.reply[slot]
    side["tag_visible"] = visible
    if not visible:
        side["tag_position"] = side["label_condition"] = None


def _confirm_error(ctx: AuditContext) -> str | None:
    """Why the tag confirmation call failed, or None."""
    return next((look.result.error for look in ctx.looks.values() if not look.result.ok), None)


def _tag_seen(ctx: AuditContext, slot: str) -> bool:
    """A tag was seen in a slot: the audit call saw one, or a tag-like number was found
    (a maker's website QR code does not count)."""
    return _gemini_saw_tag(ctx, slot) or any(is_tag_like(r.value) for r in slot_readings(ctx, slot))


def _tag_lost_in_blur(ctx: AuditContext) -> bool:
    """True when no tag was seen in the tagging photos and every one of them is blurred.

    Blurred photos cannot show that there is no tag (docs/AUDIT_LOGIC.md section 6): the tag then
    counts as visible but not readable, which is a REVIEW. For the tagging photos only: the auditor
    can retake the audit photos, and is asked for a close-up of the tag.
    """
    return _all_blurred(ctx, TAGGING) and not _tag_seen(ctx, TAGGING)


def tag_visible(ctx: AuditContext, slot: str) -> bool:
    """A tag counts as visible in a slot when one was seen there, or when it can be hidden by the
    blur of the tagging photos."""
    return _tag_seen(ctx, slot) or (slot == TAGGING and _tag_lost_in_blur(ctx))


def _audit_tag_blurred(ctx: AuditContext) -> str | None:
    """The sentence for a tag that was not seen at audit while an audit photo is blurred, or None.

    The tag may be in the blurred photo, so the sentence names that photo. It is still a FAIL:
    the auditor can take the photo again.
    """
    if _tag_seen(ctx, AUDIT):
        return None
    numbers = [str(p.number) for p in ctx.photos if p.slot == AUDIT and (p.seen or {}).get("blurred")]
    if not numbers:
        return None
    photos = f"audit photo {numbers[0]} is" if len(numbers) == 1 else f"audit photos {_and(numbers)} are"
    return BLURRED_AUDIT_TAG.format(photos=photos)


def decide_tags(ctx: AuditContext):
    return decide_tag_number(
        slot_readings(ctx, TAGGING),
        slot_readings(ctx, AUDIT),
        registered=getattr(ctx.req, "tag_number", None),
        tagging_tag_visible=tag_visible(ctx, TAGGING),
        audit_tag_visible=tag_visible(ctx, AUDIT),
    )


# --- what a slot's photos show ----------------------------------------------------------------
def _head_word(text) -> str:
    """The last word of an object phrase, in small letters: "black gaming laptop" gives "laptop"."""
    words = re.findall(r"[a-z0-9]+", str(text or "").lower())
    return words[-1] if words else ""


def _other_objects(ctx, slot: str) -> tuple[list, list]:
    """The photos of a slot that Gemini listed as showing another object: (kept, set aside).

    Gemini sometimes lists a photo of the asset because of something that only stands behind or
    beside it (a juice carton behind a laptop). Such an entry is set aside when the photo's own
    answer contradicts it: the photo shows an asset, its own main object is the same kind of thing
    as the slot's asset (the same last word), and the listed object is named and is another kind
    of thing. A photo that shows nothing useful is set aside too: it cannot show another object, it
    has its own line in `upload_issues`, and the other photos decide. Every other entry is kept.
    """
    side = ctx.reply[slot] if ctx.reply else {}
    asset_word = _head_word(side.get("asset"))
    kept, set_aside = [], []
    for entry in side.get("other_objects") or []:
        seen = entry["photo"].seen or {}
        useless = seen.get("shows") == SHOWS_NOTHING
        background = (
            bool(asset_word)
            and seen.get("shows") == SHOWS_ASSET
            and _head_word(seen.get("object")) == asset_word
            and entry["object"] != UNNAMED_OBJECT
            and _head_word(entry["object"]) != asset_word
        )
        (set_aside if background or useless else kept).append(entry)
    return kept, set_aside


def _asset_photos_blurred(ctx, slot: str) -> bool:
    """True when every photo of a slot that shows the asset is blurred. One clear photo of the
    asset is enough to judge its condition."""
    shown = [p for p in ctx.photos if p.slot == slot and p.sendable and p.shows == SHOWS_ASSET]
    return bool(shown) and all((p.seen or {}).get("blurred") for p in shown)


def _slot_state(ctx, slot: str) -> dict:
    """The asset side of one slot: is the asset visible, is it only the box, are there photos
    of another object."""
    side = ctx.reply[slot] if ctx.reply else {}
    shows = [p.shows for p in ctx.photos if p.slot == slot and p.sendable]
    # Only the box: a photo shows packaging and no photo shows the asset's own body. This rests on
    # what each photo shows, not on the asset description, which can be read off a carton's label.
    box_only = (
        SHOWS_PACKAGING in shows and SHOWS_ASSET not in shows
        and not asset_is_packaging(getattr(ctx.req, "asset_name", None))
    )
    return {
        "box_only": box_only,
        "visible": bool(side.get("asset_visible")) and not box_only,
        "others": _other_objects(ctx, slot)[0],
        "asset": side.get("asset"),
    }


def _mixed_message(ctx, slot: str, state: dict) -> str:
    """The sentence for a slot whose photos show two different objects."""
    odd = state["others"][0]
    rest = [
        p for p in ctx.photos
        if p.slot == slot and p.sendable and p.shows != SHOWS_NOTHING
        and not any(p is o["photo"] for o in state["others"])
    ]
    text = f"The {slot} photos do not all show the same asset: {odd['photo'].name} shows {_article(odd['object'])}"
    if state["asset"] and rest:
        others = "the other photo shows" if len(rest) == 1 else "the other photos show"
        text += f", while {others} {_article(state['asset'])}."
    else:
        text += ", which is a different object from the rest."
    return text + (" Upload photos of one asset only." if slot == AUDIT else " " + TAGGING_RECORD)


def _asset_gate(ctx) -> tuple[str, str] | None:
    """(status, reason) when the asset checks cannot be judged normally, else None.

    What the auditor can fix comes first. Everything is a FAIL except tagging photos that simply
    do not show the asset (for example only a tag close-up), which is a REVIEW.
    """
    audit, tagging = _slot_state(ctx, AUDIT), _slot_state(ctx, TAGGING)
    if audit["others"]:
        return FAIL, _mixed_message(ctx, AUDIT, audit)
    if tagging["others"]:
        return FAIL, _mixed_message(ctx, TAGGING, tagging)
    if audit["box_only"]:
        return FAIL, AUDIT_BOX_ONLY
    if not audit["visible"]:
        return FAIL, NO_AUDIT_ASSET
    if tagging["box_only"]:
        return FAIL, TAGGING_BOX_ONLY
    if not tagging["visible"]:
        return REVIEW, NO_TAGGING_ASSET
    return None


# --- different asset --------------------------------------------------------------------------
def _serial_key(value) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def serial_conflict(tagging_serial, audit_serial) -> bool:
    """True only when the two serial numbers clearly conflict.

    Both must be read (SERIAL_MIN_CHARS or more letters and digits). They conflict when
    SERIAL_CONFLICT_CHARS or more characters differ. Fewer differences are treated as a misread,
    and one number being part of the other as a partial read: neither is a conflict.
    """
    t, a = _serial_key(tagging_serial), _serial_key(audit_serial)
    if len(t) < SERIAL_MIN_CHARS or len(a) < SERIAL_MIN_CHARS:
        return False
    if t in a or a in t:
        return False
    return edit_distance(t, a) >= SERIAL_CONFLICT_CHARS


def _maker_code_difference(ctx) -> tuple[str, str] | None:
    """(code at tagging, code at audit) when the scanned manufacturer codes differ, else None."""
    decision = ctx.tag_decision
    tags = [getattr(ctx.req, "tag_number", None)]
    tags += [r.value for slot in (TAGGING, AUDIT) for r in slot_readings(ctx, slot) if r.source == VISION]
    if decision is not None:  # two different tags in one slot are shown as "X and Y"
        tags += [v for side in (decision.tagging, decision.audit) for v in str(side or "").split(" and ")]
    tagging, audit = (
        maker_codes([c["value"] for p in ctx.photos if p.slot == slot for c in p.codes], tags)
        for slot in (TAGGING, AUDIT)
    )
    return different_maker_codes(tagging, audit)


def _different_asset(ctx) -> tuple[str, str] | None:
    """(sentence, which rule) when the audit photos show another asset than the tagging photos."""
    reply = ctx.reply
    if not reply or _asset_gate(ctx):
        return None
    tagging, audit = reply[TAGGING], reply[AUDIT]
    if serial_conflict(tagging["serial_number"], audit["serial_number"]):
        return (
            f"{DIFFERENT_ASSET} The serial number is {tagging['serial_number']} in the tagging photos "
            f"and {audit['serial_number']} in the audit photos.",
            "serial numbers conflict",
        )
    if reply["same_asset"] == "different":
        detail = reply["same_asset_reason"] or (
            f"The tagging photos show {_article(tagging['asset'] or 'the tagged item')}, "
            f"and the audit photos show {_article(audit['asset'] or 'another item')}."
        )
        return f"{DIFFERENT_ASSET} {as_sentence(detail)}", "same_asset=different"
    if reply["same_colour"] == "different":
        # A clearly different colour is a different asset, even when Gemini calls the item the same.
        if tagging["colour"] and audit["colour"]:
            detail = (
                f"Its colour is {tagging['colour']} in the tagging photos and {audit['colour']} "
                f"in the audit photos."
            )
        else:
            detail = "Its colour is clearly different in the tagging photos and in the audit photos."
        return f"{DIFFERENT_ASSET} {detail}", "same_colour=different"
    return None


def _different_sentence(ctx) -> str | None:
    found = _different_asset(ctx)
    return found[0] if found else None


def _different_asset_and_tag(ctx) -> str | None:
    """The different-asset sentence for the tag position and tag tamper checks, or None.

    A different asset with a different tag number: the tag photos show another asset's tag, so its
    position and label are not compared. A different asset with the SAME tag number: the tag itself
    was moved to another asset, so both checks are judged as usual.
    """
    decision = ctx.tag_decision
    if decision is not None and decision.status == PASS:
        return None
    return _different_sentence(ctx)


# --- tag checks -------------------------------------------------------------------------------
def _missing_tag(ctx, a_vis: bool, t_vis: bool) -> tuple[str | None, str] | None:
    """(status, reason) of the tag position and tag tamper checks when a slot shows no tag, or None.

    No tag at tagging: there is nothing to compare, so the check is not made (status None). A tag at
    tagging and none at audit: FAIL.
    """
    if not t_vis:
        return None, NO_TAGGING_TAG
    if not a_vis:
        return FAIL, _audit_tag_blurred(ctx) or NO_AUDIT_TAG
    return None


def _with_sources(ctx, check: dict) -> dict:
    """Add where each shown tag number came from: "decoded" (barcode) or "vision" (read)."""
    reason = check.pop("reason")
    check["tagging_source"] = reading_source(check["tagging"], slot_readings(ctx, TAGGING))
    check["audit_source"] = reading_source(check["audit"], slot_readings(ctx, AUDIT))
    check["reason"] = reason
    return check


def _tagnumber(ctx, decisions) -> dict:
    registered = getattr(ctx.req, "tag_number", None)
    extra = {"registered": registered} if registered else {}
    d = ctx.tag_decision
    if _call_failed(ctx):
        # A decoded match still settles the tag; anything else is incomplete.
        if d is not None and d.status == PASS:
            decisions["tagnumber"] = d.detail + " (audit call failed; settled by decode)"
            return _with_sources(ctx, _check(PASS, d.tagging, d.audit, d.reason, **extra))
        decisions["tagnumber"] = "audit call failed -> incomplete"
        return _with_sources(ctx, _incomplete_check("audit", **extra))
    if d.status == PASS and _confirm_error(ctx):
        decisions["tagnumber"] = d.detail + " (the tag confirmation call failed) -> incomplete"
        return _with_sources(ctx, _incomplete_check("tag number check", **extra))
    decisions["tagnumber"] = d.detail
    reason = d.reason
    if reason == NO_AUDIT_TAG:
        reason = _audit_tag_blurred(ctx) or NO_AUDIT_TAG
    return _with_sources(ctx, _check(d.status, d.tagging, d.audit, reason, **extra))


def _tagposition(ctx, decisions) -> dict:
    if _call_failed(ctx):
        decisions["tagposition"] = "audit call failed -> incomplete"
        return _incomplete_check("audit")
    reply = ctx.reply
    t_vis, a_vis = tag_visible(ctx, TAGGING), tag_visible(ctx, AUDIT)
    t_pos = reply[TAGGING]["tag_position"] if reply else None
    a_pos = reply[AUDIT]["tag_position"] if reply else None
    # No tag was seen in the blurred tagging photos: an answer about a move has nothing behind it.
    change = reply["position_change"] if reply and not _tag_lost_in_blur(ctx) else None
    shown_t = _cap(t_pos) if t_pos else ("Not shown" if t_vis else NO_TAG_SHOWN)
    shown_a = _cap(a_pos) if a_pos else ("Not shown" if a_vis else NO_TAG_SHOWN)
    # A slot with no tag says so, also when the asset is a different one.
    different = _different_asset_and_tag(ctx) if (a_vis and t_vis) else None
    missing = _missing_tag(ctx, a_vis, t_vis)
    if missing:
        status, reason = missing
    elif different:
        status, reason = FAIL, different
    elif change == "moved":
        status = FAIL
        if t_pos and a_pos:
            detail = f"At tagging it was {_at(t_pos)}, and at audit it is {_at(a_pos)}."
        else:
            detail = as_sentence(reply["position_reason"]) or ""
        reason = f"The tag has moved since tagging. {detail}".strip()
    elif change == "shifted":
        # The same side or part of the asset, another spot on it. Gemini is not reliable enough on
        # such small differences (left or right on one panel) to fail the audit: a person checks.
        status = REVIEW
        if t_pos and a_pos:
            detail = f"At tagging it was {_at(t_pos)}, and at audit it is {_at(a_pos)}."
        else:
            detail = as_sentence(reply["position_reason"]) or ""
        reason = " ".join(part for part in (
            "The tag may have shifted on the same part of the asset since tagging.",
            detail,
            "Please check the position of the tag.",
        ) if part)
    elif change == "unchanged":
        status = PASS
        place = a_pos or t_pos
        reason = (
            f"The tag is in the same place at tagging and at audit, {_at(place)}." if place
            else "The tag is in the same place on the asset at tagging and at audit."
        )
    elif not a_pos and not t_pos:
        # Neither time shows the tag's place (a tag close-up plus a wide shot of a large asset).
        # A new audit photo would still have nothing to be compared with: REVIEW, no upload asked.
        status = REVIEW
        reason = (
            "The position of the tag could not be compared, because neither the tagging photos nor "
            "the audit photos show where the tag is on the asset."
        )
    elif not a_pos:
        status = FAIL
        reason = (
            "The audit photos do not show where the tag is on the asset. "
            "Upload a photo of the asset with the tag visible."
        )
    elif not t_pos:
        status = REVIEW
        reason = "The tagging photos do not show where the tag was placed, so its position could not be compared."
    else:
        status = REVIEW
        reason = "The position of the tag could not be compared. " + (as_sentence(reply["position_reason"]) or "")
    decisions["tagposition"] = (
        f"change={change} tagging={t_pos} audit={a_pos} -> {status}" + (" (different asset)" if different else "")
    )
    return _check(status, shown_t, shown_a, reason)


# A number in a sentence that is long enough to be a tag number. Not "5410" (a model), and not the
# digits of "1A23456" (a serial number).
_LONG_NUMBER_RE = re.compile(r"(?<!\w)\d{5,}(?!\w)")


def _with_shown_tag_numbers(ctx, sentence: str) -> str:
    """Gemini's sentence with the tag numbers that the tag number check shows.

    Gemini reads the numbers in the photos by eye and can miscount the zeros: "1000000142" for the
    scanned "10000142". Such a number is replaced by the one the check shows. When a number is not
    clearly one of the two tags, the whole sentence is left out ("" is returned), so `msg` never
    contradicts the tag number check. The same when two numbers turn out to be one tag: "changed from
    X to X" would make no sense.
    """
    decision = ctx.tag_decision
    # Two different tags in one slot are shown as "X and Y"; "Not readable" is not a number.
    shown = {
        value for side in ((decision.tagging, decision.audit) if decision else ())
        for value in str(side or "").split(" and ") if is_tag_like(value)
    }
    put_in = {}  # each number of the sentence -> the number the message shows for it ("" = not clear)

    def checked(match) -> str:
        number = match.group()
        if any(number in re.findall(r"\d+", value) for value in shown):
            put_in[number] = number
        else:
            same = [value for value in shown if numbers_match(number, value, exact=False)]
            put_in[number] = same[0] if len(same) == 1 else ""
        return put_in[number]

    sentence = _LONG_NUMBER_RE.sub(checked, sentence)
    unclear = "" in put_in.values() or len(set(put_in.values())) < len(put_in)
    return "" if unclear else sentence


def _tagtamper(ctx, decisions) -> dict:
    if _call_failed(ctx):
        decisions["tagtamper"] = "audit call failed -> incomplete"
        return _incomplete_check("audit")
    reply = ctx.reply
    t_vis, a_vis = tag_visible(ctx, TAGGING), tag_visible(ctx, AUDIT)
    lost_in_blur = _tag_lost_in_blur(ctx)

    def shown(slot, visible, which_label=""):
        if lost_in_blur and slot == TAGGING:
            return "Not readable"
        cond = reply[slot]["label_condition"] if reply else None
        if which_label:
            # A replaced label: say which label each value describes ("Original label, intact").
            return f"{which_label}, {cond[:1].lower() + cond[1:]}" if cond else which_label
        return _cap(cond) if cond else ("Tag visible" if visible else NO_TAG_SHOWN)

    signs = reply["tamper_signs"] if reply else []
    label = reply["label"] if reply and not lost_in_blur else None
    seen = as_sentence(reply["tamper_reason"]) if reply and reply["tamper_reason"] else ""
    seen = _with_shown_tag_numbers(ctx, seen)
    names = _and([TAMPER_SIGNS[s] for s in signs])
    replaced = False
    # A slot with no tag says so, also when the asset is a different one.
    different = _different_asset_and_tag(ctx) if (a_vis and t_vis) else None
    missing = _missing_tag(ctx, a_vis, t_vis)
    if missing:
        status, reason = missing
    elif different:
        status, reason = FAIL, different
    elif label == LABEL_REPLACED:
        replaced = True
        status = FAIL
        reason = "The tag label has been replaced since tagging."
        if signs:
            reason += f" Signs seen on it: {names}."
        reason = f"{reason} {seen}".strip()
    elif signs:
        status = FAIL
        reason = f"The tag shows signs of tampering: {names}. {seen}".strip()
    else:
        status = PASS
        reason = (
            "The tag label is the same as at tagging and shows no signs of tampering." if label == LABEL_SAME
            else "The tag shows no signs of tampering."
        )
    decisions["tagtamper"] = f"label={label} signs={signs} -> {status}" + (" (different asset)" if different else "")
    return _check(
        status,
        shown(TAGGING, t_vis, "Original label" if replaced else ""),
        shown(AUDIT, a_vis, "Different label" if replaced else ""),
        reason,
    )


# --- asset checks -----------------------------------------------------------------------------
def _brand_key(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _brand_words(value: str | None) -> set[str]:
    return set(re.findall(r"[A-Z0-9]+", str(value or "").upper()))


def brands_match(a: str, b: str) -> bool:
    """The code rule for two brand names: the backup when Gemini cannot tell."""
    ka, kb = _brand_key(a), _brand_key(b)
    if not ka or not kb:
        return True
    if ka == kb:
        return True
    # One name containing the other is the same brand: every word of the shorter name is in the
    # longer one ("HP" and "HP Victus", "Victus" and "HP Victus").
    wa, wb = _brand_words(a), _brand_words(b)
    if wa <= wb or wb <= wa:
        return True
    short, long_ = sorted((ka, kb), key=len)
    return len(short) >= 3 and long_.startswith(short)


def _slot_condition(reply, slot) -> dict:
    side = reply[slot] if reply else {}
    out = {
        "grade": side.get("grade"),
        "condition_score": side.get("condition_score"),
        "summary": as_sentence(side.get("summary")),
    }
    if config.condition_full():
        for key in ("cosmetic_condition", "structural_condition", "functional_status", "cleanliness",
                    "wear_level", "usability", "repair_recommendation", "estimated_remaining_life"):
            out[key] = side.get(key)
        out["missing_parts"] = side.get("missing_parts") or []
    return out


def _damage_phrase(item: dict) -> str:
    """One damage as it reads inside a sentence: Gemini's own phrase, or one built from the fields."""
    described = (item.get("description") or "").rstrip(".")
    if described:
        # It is asked to start with "a" or "an": inside a sentence that word is not capitalised.
        if described.split(" ", 1)[0].lower() in ("a", "an", "the"):
            described = described[:1].lower() + described[1:]
        return described
    kind = item["type"].replace("_", " ")
    return f"{_article(item['severity'] + ' ' + kind)} on the {item['location']}".replace("on the the ", "on the ")


def _assetname(ctx, gate, t_asset: str, a_asset: str, decisions) -> dict:
    """The asset-name check: do the photos fit the registered AssetName. Only when it was sent."""
    name = ctx.req.asset_name
    record = (ctx.reply or {}).get("record") or {TAGGING: "cannot_tell", AUDIT: "cannot_tell", "reason": None}
    answers = {slot: record[slot] for slot in (TAGGING, AUDIT)}
    wrong = [slot for slot in (TAGGING, AUDIT) if answers[slot] == "mismatch"]
    if gate:
        status, reason = gate
    elif wrong:
        status = FAIL
        where = "tagging photos and in the audit photos" if len(wrong) == 2 else f"{wrong[0]} photos"
        reason = f"The asset in the {where} does not match the registered asset name ({name})."
        if record["reason"]:
            reason += " " + as_sentence(record["reason"])
    elif "match" in answers.values():
        status, reason = PASS, f"The asset in the photos matches the registered asset name ({name})."
    else:
        status, reason = PASS, f"The registered asset name ({name}) could not be compared with the photos."
    decisions["assetname"] = f"name={name!r} tagging={answers[TAGGING]} audit={answers[AUDIT]} gate={gate} -> {status}"
    return _check(status, t_asset, a_asset, reason, registered=name)


def _asset_checks(ctx, decisions) -> dict:
    """assetmatch, brandmodel, assetcondition, and assetname when AssetName was sent."""
    name_sent = bool(getattr(ctx.req, "asset_name", None))
    if _call_failed(ctx):
        keys = ["assetmatch", "brandmodel", "assetcondition"] + (["assetname"] if name_sent else [])
        for key in keys:
            decisions[key] = "audit call failed -> incomplete"
        incomplete = _incomplete_check("audit")
        out = {"assetmatch": incomplete, "brandmodel": dict(incomplete)}
        out["assetcondition"] = {
            "status": None, "tagging": None, "audit": None, "damage_items": [], "reason": incomplete["reason"],
        }
        if name_sent:
            out["assetname"] = _incomplete_check("audit", registered=ctx.req.asset_name)
        return out

    reply = ctx.reply
    gate = _asset_gate(ctx)
    # A different asset fails all three checks with the same sentence (it appears once in msg).
    found = _different_asset(ctx)
    different, rule = found if found else (None, None)
    marker = f" (different asset: {rule})" if different else ""
    t_side = reply[TAGGING] if reply else {}
    a_side = reply[AUDIT] if reply else {}
    out = {}

    # Same asset
    t_asset = _cap(t_side.get("asset") or "") or "Not visible"
    a_asset = _cap(a_side.get("asset") or "") or "Not visible"
    maker = None
    if gate:
        status, reason = gate
    elif different:
        status, reason = FAIL, different
    elif reply["same_asset"] == "same":
        status, reason = PASS, reply["same_asset_reason"] or "The same asset is shown at tagging and at audit."
        maker = _maker_code_difference(ctx)
        if maker:
            # The assets look the same, but the manufacturer label does not: a person checks.
            status, reason = REVIEW, MAKER_CODE_DIFFERS.format(tagging=maker[0], audit=maker[1])
    else:
        status = REVIEW
        reason = (
            "The photos do not show enough of the asset to confirm that it is the same one. "
            + (as_sentence(reply["same_asset_reason"]) or "")
        )
    # Photos Gemini listed as another object although their own main object is the asset.
    set_aside = [
        f"{entry['photo'].short_id}: {entry['object']}"
        for slot in (TAGGING, AUDIT) for entry in _other_objects(ctx, slot)[1]
    ]
    background = f" background objects set aside={set_aside}" if set_aside else ""
    decisions["assetmatch"] = (
        f"same_asset={reply['same_asset'] if reply else None} same_colour={reply['same_colour'] if reply else None} "
        f"serial tagging={t_side.get('serial_number')} audit={a_side.get('serial_number')} "
        f"gate={gate}{background}" + (f" manufacturer codes differ={maker}" if maker else "")
        + f" -> {status}{marker}"
    )
    out["assetmatch"] = _check(status, t_asset, a_asset, reason)

    # Brand: Gemini's own answer decides; the code rule decides when Gemini cannot tell.
    t_brand, a_brand = t_side.get("brand"), a_side.get("brand")
    brand_note = ""
    if gate:
        status, reason = gate
    elif different:
        status, reason = FAIL, different
    elif t_brand and a_brand:
        by_code, by_gemini = ("same" if brands_match(t_brand, a_brand) else "different"), reply["same_brand"]
        decided = by_gemini if by_gemini in ("same", "different") else by_code
        brand_note = (
            f" same_brand: gemini={by_gemini} code={by_code} "
            f"decided_by={'gemini' if by_gemini in ('same', 'different') else 'code rule'}"
        )
        if decided == "same":
            status, reason = PASS, "The brand is the same at tagging and at audit."
        else:
            status = FAIL
            reason = (
                f"The brand does not match: the tagging photos show {t_brand}, "
                f"but the audit photos show {a_brand}."
            )
    elif t_brand or a_brand:
        where = "tagging" if t_brand else "audit"
        status, reason = PASS, f"The brand could be read only in the {where} photos, so it was not compared."
    else:
        status, reason = PASS, "No brand could be read on the asset at tagging or at audit."
    decisions["brandmodel"] = f"tagging={t_brand} audit={a_brand}{brand_note} -> {status}{marker}"
    out["brandmodel"] = _check(status, t_brand or "Not visible", a_brand or "Not visible", reason)

    # Condition
    items = reply["damage_items"] if reply else []
    threshold = SEVERITY_RANK.get(config.CONDITION_FAIL_SEVERITY, SEVERITY_RANK["moderate"])
    failing = [i for i in items if i["change"] in ("new", "worsened") and SEVERITY_RANK[i["severity"]] >= threshold]
    minor_new = [i for i in items if i["change"] in ("new", "worsened") and i not in failing]
    if gate:
        status, reason = gate
    elif different:
        status, reason = FAIL, different
    elif failing:
        status = FAIL
        new = [i for i in failing if i["change"] == "new"]
        worse = [i for i in failing if i["change"] == "worsened"]
        parts = []
        if new:
            parts.append("The asset has new damage since tagging: " + _and([_damage_phrase(i) for i in new[:3]]) + ".")
        if worse:
            parts.append("Damage has become worse since tagging: " + _and([_damage_phrase(i) for i in worse[:3]]) + ".")
        reason = " ".join(parts)
    elif _asset_photos_blurred(ctx, AUDIT):
        # Damage that was still seen fails above. Without it, blurred audit photos cannot show
        # that the asset is undamaged. The auditor can retake them: FAIL with an upload request.
        status, reason = FAIL, BLURRED_AUDIT
    elif _asset_photos_blurred(ctx, TAGGING):
        # The tagging photos cannot be retaken: a person decides, and no upload is asked for.
        status, reason = REVIEW, BLURRED_TAGGING
    elif minor_new:
        status = PASS
        lead = (
            "Only minor new wear since tagging: " if all(i["severity"] == "minor" for i in minor_new)
            else "The new damage since tagging is below the level that fails the audit: "
        )
        reason = lead + _and([_damage_phrase(i) for i in minor_new[:3]]) + "."
    else:
        status, reason = PASS, "No new damage since tagging."
    blurred = [p.short_id for p in ctx.photos if (p.seen or {}).get("blurred")]
    decisions["assetcondition"] = (
        f"items={[(i['location'], i['type'], i['severity'], i['change']) for i in items]} "
        f"threshold={config.CONDITION_FAIL_SEVERITY}"
        + (f" blurred photos={blurred}" if blurred else "")
        + f" -> {status}{marker}"
    )
    out["assetcondition"] = {
        "status": status,
        "tagging": _slot_condition(reply, TAGGING),
        "audit": _slot_condition(reply, AUDIT),
        "damage_items": items,
        "reason": as_sentence(reason),
    }

    if name_sent:
        out["assetname"] = _assetname(ctx, gate, t_asset, a_asset, decisions)
    return out


# --- recapture --------------------------------------------------------------------------------
def _recapture(ctx, decisions) -> dict | None:
    outcome = ctx.recapture
    if outcome is None:
        return None
    flagged = outcome.flagged
    by_slot = {TAGGING: [], AUDIT: []}
    for f in flagged:
        by_slot[f["photo"].slot].append(f["photo"])

    def shown(slot):
        photos = by_slot[slot]
        if not photos:
            return "No screen or printout photos"
        return ", ".join(f"{_cap(p.name)} looks like a photo of a screen or a printout" for p in photos)

    if flagged and config.RECAPTURE_ENFORCE:
        sentences = [
            f"{_cap(f['photo'].name)} looks like a photo of a screen or a printout, not of the asset itself. "
            f"Take the photo directly of the asset."
            for f in flagged
        ]
        decisions["recapture"] = f"flagged={[(f['photo'].short_id, f['cues'], f['confidence']) for f in flagged]} -> FAIL"
        return _check(FAIL, shown(TAGGING), shown(AUDIT), " ".join(sentences))
    if not outcome.ok:
        decisions["recapture"] = f"errors={outcome.errors} -> incomplete"
        return _incomplete_check("screen photo check")
    if flagged:
        decisions["recapture"] = (
            f"flagged={[(f['photo'].short_id, f['cues'], f['confidence']) for f in flagged]} "
            f"-> logged only (RECAPTURE_ENFORCE=false)"
        )
    else:
        decisions["recapture"] = "nothing flagged -> PASS"
    return _check(PASS, "No screen or printout photos", "No screen or printout photos",
                  "No photo looks like a photo of a screen or a printout.")


# --- a time with only black or blank photos ---------------------------------------------------
def _blank_reason(blank_slots: list[str]) -> str:
    if TAGGING in blank_slots and AUDIT in blank_slots:
        return BLANK_BOTH
    return BLANK_TAGGING if TAGGING in blank_slots else BLANK_AUDIT


def _blank_checks(ctx, decisions) -> dict:
    """Every check when a whole time has only black or blank photos (ctx.blank_slots).

    No Gemini call was made, so nothing can be compared: every check fails with the same sentence,
    which msg says once. The blank time shows "Black or blank", the other time shows nothing.
    """
    reason = _blank_reason(ctx.blank_slots)
    t_shown = BLANK_SHOWN if TAGGING in ctx.blank_slots else None
    a_shown = BLANK_SHOWN if AUDIT in ctx.blank_slots else None
    registered = getattr(ctx.req, "tag_number", None)
    name = getattr(ctx.req, "asset_name", None)
    checks = {
        "tagnumber": _with_sources(
            ctx, _check(FAIL, t_shown, a_shown, reason, **({"registered": registered} if registered else {}))
        ),
        "tagposition": _check(FAIL, t_shown, a_shown, reason),
        "tagtamper": _check(FAIL, t_shown, a_shown, reason),
        "assetmatch": _check(FAIL, t_shown, a_shown, reason),
        "brandmodel": _check(FAIL, t_shown, a_shown, reason),
        "assetcondition": {
            "status": FAIL,
            "tagging": _slot_condition(None, TAGGING),
            "audit": _slot_condition(None, AUDIT),
            "damage_items": [],
            "reason": as_sentence(reason),
        },
    }
    if name:
        checks["assetname"] = _check(FAIL, t_shown, a_shown, reason, registered=name)
    # The screen photo check did not run either: when it is switched on, it fails the same way.
    checks["recapture"] = _check(FAIL, t_shown, a_shown, reason) if config.RECAPTURE_DETECTION_ENABLED else None
    line = f"every {' and every '.join(ctx.blank_slots)} photo is black or blank -> no Gemini call -> FAIL"
    for key, check in checks.items():
        if check is not None:
            decisions[key] = line
    return checks


# --- upload problems --------------------------------------------------------------------------
def _photo_issues(photos) -> list[str]:
    issues = []
    for p in photos:
        name = _cap(p.name)
        if not p.opened:
            if p.open_error and p.open_error.startswith("larger than"):
                issues.append(f"{name} is {p.open_error}, the size limit.")
            else:
                issues.append(f"{name} could not be opened as an image.")
        elif p.blank_reason:
            issues.append(f"{name} is black or blank, so nothing can be seen in it.")
        elif p.shows == SHOWS_NOTHING:
            issues.append(f"{name} is too dark or blurred, or does not show the asset or its tag.")
        elif (p.seen or {}).get("blurred"):
            # A note only: the photo is still used, and no verdict rests on this line.
            issues.append(f"{name} is blurred, so small details may not be visible.")
    return issues


# --- whole response ---------------------------------------------------------------------------
def _error_code(step: str, error: str | None) -> str:
    """The short code for the response: the step, then the cause ("AUDIT_CALL_FAILED: API_FAILURE").

    The technical text of the error stays in the logs and the debug file.
    """
    cause = str(error or "").split(":", 1)[0].strip()
    return f"{step}: {cause}" if re.fullmatch(r"[A-Z_]+", cause) else step


def build_response(ctx: AuditContext) -> tuple[dict, dict]:
    decisions: dict[str, str] = {}
    checks: dict = {}
    if ctx.blank_slots:
        checks.update(_blank_checks(ctx, decisions))
    else:
        checks["tagnumber"] = _tagnumber(ctx, decisions)
        checks["tagposition"] = _tagposition(ctx, decisions)
        checks["tagtamper"] = _tagtamper(ctx, decisions)
        checks.update(_asset_checks(ctx, decisions))
        checks["recapture"] = _recapture(ctx, decisions)

    extras: list[tuple[str, str, str]] = []  # (reason key, status, sentence)
    errors: list[str] = []

    # Processing errors.
    incomplete_sentences = []
    for key in CHECK_KEYS:
        check = checks.get(key)
        # A tag check that is not made (no tag at tagging) has no status either, but nothing went wrong.
        if check is not None and check["status"] is None and check["reason"] != NO_TAGGING_TAG:
            incomplete_sentences.append(check["reason"])
    if _call_failed(ctx):
        errors.append(_error_code("AUDIT_CALL_FAILED", ctx.result.error))
    elif checks["tagnumber"]["status"] is None and _confirm_error(ctx):
        errors.append(_error_code("TAG_CONFIRM_FAILED", _confirm_error(ctx)))
    if ctx.recapture is not None and checks["recapture"] and checks["recapture"]["status"] is None:
        failed = next((r.error for r in ctx.recapture.results if r.error), None)
        errors.append(_error_code("RECAPTURE_FAILED", failed))
    for sentence in dict.fromkeys(incomplete_sentences):
        extras.append((REASON_CHECKS_INCOMPLETE, FAIL, sentence))

    # Upload problems: photos that could not be used, blurred photos, photos of another object,
    # reused photos, and the same photo uploaded twice in one time.
    issues = _photo_issues(ctx.photos)
    if ctx.reply:
        for slot in (AUDIT, TAGGING):
            state = _slot_state(ctx, slot)
            if state["others"]:
                issues.append(_mixed_message(ctx, slot, state))
    for audit_photo, tagging_photo, _distance in ctx.reused:
        sentence = (
            f"{_cap(audit_photo.name)} is the same picture as {tagging_photo.name}. "
            f"Take a new photo of the asset."
        )
        extras.append((REASON_REUSED_PHOTO, FAIL, sentence))
        issues.append(sentence)
    # The same photo twice in one time: a note only, it never changes the verdict.
    for later, earlier, _distance in ctx.repeated:
        issues.append(f"{_cap(later.name)} is the same picture as {earlier.name}.")

    statuses =[c["status"] for c in checks.values() if c is not None] + [s for _, s, _ in extras]
    finalverdict = worst_status(statuses)
    if any(key == REASON_CHECKS_INCOMPLETE for key, _, _ in extras):
        finalverdict = FAIL

    reason_keys: list[str] = []
    sentences: list[str] = []
    for wanted in (REASON_CHECKS_INCOMPLETE, REASON_REUSED_PHOTO):
        for key, _status, sentence in extras:
            if key == wanted:
                if key not in reason_keys:
                    reason_keys.append(key)
                sentences.append(sentence)
    # A different asset is the main finding: its check and sentence come first.
    check_order = CHECK_KEYS
    if _different_sentence(ctx):
        check_order = ("assetmatch", *(key for key in CHECK_KEYS if key != "assetmatch"))
    for key in check_order:
        check = checks.get(key)
        if check is not None and check["status"] in (REVIEW, FAIL):
            reason_keys.append(key)
            sentences.append(check["reason"])

    response = {
        "CustomerId": getattr(ctx.req, "customer_id", None),
        "checks": checks,
        "upload_issues": [as_sentence(i) for i in dict.fromkeys(issues)],
        "finalverdict": finalverdict,
        "finalverdict_reason": reason_keys if finalverdict != PASS else [],
        "msg": join_sentences(sentences) if finalverdict != PASS else None,
        "error": ", ".join(errors) if errors else None,
    }
    return sanitize_output(response), decisions
