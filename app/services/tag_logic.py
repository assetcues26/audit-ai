"""Tag number rules: decode (zxing, exact) first, vision (Gemini read) second, compared in code.

Matching is exact for decoded values. Model reads get two tolerances: a zero-run tolerance, and
registered digits inside a longer printed code. The table:

  Tagging / Audit      same      differs by 1-2 characters   clearly different
  decode  / decode     PASS      FAIL                        FAIL
  any vision read      PASS      REVIEW                      FAIL

The check passes on the tag number only. A decoded value that is some other code (a maker's
serial barcode) is set aside and never decides: see `set_aside_in_both`. The codes of the manufacturer
label are compared for the asset check only: see `maker_codes`.

A tag can show two numbers, one at its QR code and one in print. The number of the QR code is then
the tag number, also when Gemini read the other one: see `use_qr_numbers`.

Two rules come before the table:
- two clearly different tag numbers in the photos of one slot always fail (`two_tags`);
- a slot whose photos show no tag at all fails.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.constants import FAIL, PASS, REVIEW

DECODE = "decode"
VISION = "vision"

# Gemini can miss a small tag in a clear photo, so these sentences never say that there is no tag
# (docs/AUDIT_LOGIC.md section 6).
NO_TAG_SHOWN = "Not clearly visible"  # the value shown for a time in which no tag was seen
NO_AUDIT_TAG = "No tag could be seen clearly in the audit photos. Upload a close-up of the tag."
AUDIT_TAG_UNREADABLE = "The tag in the audit photos could not be read. Upload a clear close-up of the tag."
NO_TAGGING_TAG = (
    "No tag could be seen clearly in the tagging photos, so the tag could not be compared. "
    "Please check the tagging record of this asset."
)
TAGGING_TAG_UNREADABLE = (
    "The tag number in the tagging photos could not be read, so it could not be compared with the tag at audit."
)
# Both slots lack a tag: one sentence says both, so the auditor does not fail a second time for the
# tagging side after fixing the audit side.
NO_TAG_EITHER = (
    "No tag could be seen clearly in the tagging photos or in the audit photos. Upload a close-up of the tag. "
    "Please also check the tagging record of this asset."
)
AUDIT_TAG_UNREADABLE_NO_TAGGING_TAG = (
    "The tag in the audit photos could not be read, and no tag could be seen clearly in the tagging photos. "
    "Upload a clear close-up of the tag. Please also check the tagging record of this asset."
)

# The camera app's date stamp ("10-Oct-2026", "19/09/2026", "2026-09-19") is never a tag.
_DATE_STAMP_RE = re.compile(
    r"^\d{1,2}[-/.](?:\d{1,2}|[A-Za-z]{3,9})[-/.]\d{2,4}$|^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$"
)
# 4-20 characters, at least four digits, no spaces: not a URL, not a label fragment ("S3").
_TAG_LIKE_RE = re.compile(r"^(?=(?:[^0-9]*[0-9]){4})[A-Za-z0-9][A-Za-z0-9/._-]{3,19}$")
# A leading digit + a run of >=3 zeros + suffix: a read may miscount the zeros.
_TAG_ZERO_RUN_RE = re.compile(r"^([1-9])(0{3,})(\d+)$")
# A code on a manufacturer label: letters and digits mixed. Not a link, and not a plain number.
_MAKER_CODE_RE = re.compile(r"(?=.*[A-Z])(?=.*[0-9])[A-Z0-9]{5,20}")


def is_tag_like(value) -> bool:
    text = str(value or "").strip()
    return bool(text) and not _DATE_STAMP_RE.match(text) and bool(_TAG_LIKE_RE.match(text))


def numbers_match(a: str, b: str, *, exact: bool) -> bool:
    """Same tag number. exact=True for two decoded values (checksum-exact, no tolerance)."""
    a, b = str(a or "").strip(), str(b or "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    if exact:
        return False
    if a.isdigit() and b.isdigit():
        ma, mb = _TAG_ZERO_RUN_RE.match(a), _TAG_ZERO_RUN_RE.match(b)
        if ma and mb and ma.group(1) == mb.group(1) and ma.group(3) == mb.group(3):
            return True
    # A label can print the number inside a longer code ("JLHL-DOM40000456" for 40000456): it
    # matches only when those digits are the code's ONLY digit run.
    for digits, code in ((a, b), (b, a)):
        if digits.isdigit() and len(digits) >= 5 and not code.isdigit():
            if re.findall(r"\d+", code) == [digits]:
                return True
    return False


def digit_difference(a: str, b: str) -> int | None:
    """How many positions differ, for two values of the same length; None otherwise."""
    if len(a) != len(b):
        return None
    return sum(1 for x, y in zip(a, b) if x != y)


def is_near_miss(a: str, b: str) -> bool:
    diff = digit_difference(a, b)
    return diff is not None and 1 <= diff <= 2


@dataclass
class TagReading:
    value: str
    source: str  # DECODE or VISION
    photo: str  # human photo name, e.g. "audit photo 2"
    qr: bool = False  # a scanned QR code (not another kind of barcode)

    def matches(self, other: "TagReading") -> bool:
        return numbers_match(
            self.value, other.value, exact=self.source == DECODE and other.source == DECODE
        )

    def matches_registered(self, registered: str) -> bool:
        return numbers_match(self.value, registered, exact=self.source == DECODE)


@dataclass
class TagDecision:
    status: str
    tagging: str | None
    audit: str | None
    reason: str
    detail: str  # one line for the logs and the debug file (says decode vs vision)
    rereadable: bool = False  # a re-read could change the outcome
    vision_slots: list[str] = field(default_factory=list)


def clean_readings(readings: list[TagReading]) -> list[TagReading]:
    """Tag-like values only, decode first, each value once."""
    kept: list[TagReading] = []
    seen: set[str] = set()
    for r in sorted(readings, key=lambda r: 0 if r.source == DECODE else 1):
        value = str(r.value or "").strip()
        if not is_tag_like(value) or value in seen:
            continue
        seen.add(value)
        kept.append(TagReading(value, r.source, r.photo))
    return kept


def prefer_decode(readings: list[TagReading]) -> list[TagReading]:
    """A slot's number comes from the barcode when one was scanned, otherwise from the read."""
    decoded = [r for r in readings if r.source == DECODE]
    return decoded or readings


def edit_distance(a: str, b: str) -> int:
    """How many characters must be changed, added or removed to turn one value into the other."""
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        current = [i]
        for j, y in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def _form(value: str) -> str:
    """The form of a value: every digit as 9, every letter as A, any other character as itself."""
    return "".join("9" if c.isdigit() else "A" if c.isalpha() else c for c in value)


def _is_the_tag(decoded: str, read: str) -> bool:
    """Whether a decoded value is the tag number that was read from the label.

    True when the two match, differ by at most 2 characters (a misread), or have the same form
    (same length, digits and letters in the same places). A maker's barcode is none of these:
    "5CD2479STB" beside the tag "10000058".
    """
    return (
        numbers_match(decoded, read, exact=False)
        or edit_distance(decoded, read) <= 2
        or _form(decoded) == _form(read)
    )


def split_other_codes(
    readings: list[TagReading], registered: str | None = None,
) -> tuple[list[TagReading], list[TagReading]]:
    """(tag readings, other codes) of one slot. The check passes on the tag number only.

    The tag number is the one printed on the asset tag, which the audit call reads. zxing
    decodes every barcode in a photo, so it can also return a maker's serial or product barcode.
    When a slot has both a read and decoded values, a decoded value counts only if it is that tag
    number (`_is_the_tag`). The others are set aside: they go to the logs and never decide.
    A scan equal to the registered TagNumber is never set aside.
    With no read, or no decoded value, nothing is set aside here; `set_aside_in_both` then also
    sets aside the codes the other slot set aside.
    """
    usable = [r for r in readings if is_tag_like(r.value)]
    reads = [str(r.value).strip() for r in usable if r.source == VISION]
    decoded = [r for r in usable if r.source == DECODE]
    if not reads or not decoded:
        return list(readings), []

    def is_tag(value: str) -> bool:
        return value == registered or any(_is_the_tag(value, v) for v in reads)

    others = [d for d in decoded if not is_tag(str(d.value).strip())]
    kept = [r for r in readings if not any(r is o for o in others)]
    return kept, others


def _has_read(readings: list[TagReading]) -> bool:
    return any(r.source == VISION and is_tag_like(r.value) for r in readings)


def set_aside_in_both(
    first: list[TagReading], second: list[TagReading], registered: str | None = None,
) -> tuple[list[TagReading], list[TagReading], list[TagReading]]:
    """`split_other_codes` for two slots, plus one step across them.

    A slot can only judge its codes against its own read. When a slot has no read (its tag photo
    is too blurry), a code the other slot set aside is set aside there too: otherwise a maker's
    barcode would count as the tag there ("5CD2479STB at audit"). A slot with its own read keeps
    its own judgement. A scan equal to the registered TagNumber is never set aside.
    Returns (first slot kept, second slot kept, every code set aside).
    """
    first_has_read, second_has_read = _has_read(first), _has_read(second)
    first, first_other = split_other_codes(first, registered)
    second, second_other = split_other_codes(second, registered)
    values = {str(r.value).strip() for r in [*first_other, *second_other]}

    def carried_over(r: TagReading, has_read: bool) -> bool:
        return not has_read and r.source == DECODE and str(r.value).strip() in values

    first_more = [r for r in first if carried_over(r, first_has_read)]
    second_more = [r for r in second if carried_over(r, second_has_read)]
    return (
        [r for r in first if not carried_over(r, first_has_read)],
        [r for r in second if not carried_over(r, second_has_read)],
        [*first_other, *second_other, *first_more, *second_more],
    )


def _same_or_misread(a: str, b: str) -> bool:
    return numbers_match(a, b, exact=False) or edit_distance(a, b) <= 2


def use_qr_numbers(
    readings: list[TagReading], registered: str | None = None,
) -> tuple[list[TagReading], tuple[str, str] | None]:
    """(readings of one slot, (QR number, replaced read) or None), for a tag that shows two numbers.

    A read is replaced by the scanned number when that is the only code in the same photo, and it is
    a QR code with only digits. The same read in another photo of the slot is that tag too. A read
    that fits the scan or the registered TagNumber is kept.
    """
    for read in readings:
        value = str(read.value or "").strip()
        if read.source != VISION or not is_tag_like(value) or (registered and _same_or_misread(value, registered)):
            continue
        codes = [r for r in readings if r.source == DECODE and r.photo == read.photo]
        if len(codes) != 1 or not codes[0].qr:
            continue
        number = str(codes[0].value).strip()
        if not number.isdigit() or not is_tag_like(number) or _same_or_misread(number, value):
            continue
        return [
            TagReading(number, VISION, r.photo)
            if r.source == VISION and edit_distance(str(r.value or "").strip(), value) <= 2 else r
            for r in readings
        ], (number, value)
    return readings, None


def maker_codes(scanned, tag_numbers) -> list[str]:
    """The manufacturer codes among the values scanned in one slot, in capitals (AUDIT_LOGIC.md section 8).

    Some makers put several values in one code, with commas (serial number, product number, model):
    only the first one counts. `tag_numbers` are all known tag numbers of the audit: a code that is
    one of them, or has the same form, is the asset tag and is left out.
    """
    tags = [str(t).strip().upper() for t in tag_numbers if str(t or "").strip()]
    codes: list[str] = []
    for value in scanned:
        code = str(value or "").split(",", 1)[0].strip().upper()
        if code in codes or not _MAKER_CODE_RE.fullmatch(code) or any(_is_the_tag(code, t) for t in tags):
            continue
        codes.append(code)
    return codes


def different_maker_codes(tagging: list[str], audit: list[str]) -> tuple[str, str] | None:
    """The two manufacturer codes that differ between the slots, or None.

    A code found in both slots means the same asset. Codes of another length are another kind of
    code (a part number beside a serial number) and are not compared.
    """
    if set(tagging) & set(audit):
        return None
    return next(((t, a) for t in tagging for a in audit if len(t) == len(a)), None)


def reading_source(value, readings: list[TagReading]) -> str | None:
    """Where a shown tag number came from: "decoded" (barcode), "vision" (read), or None."""
    value = str(value or "").strip()
    sources = {r.source for r in readings if value and str(r.value or "").strip() == value}
    if DECODE in sources:
        return "decoded"
    return "vision" if VISION in sources else None


def two_tags(readings: list[TagReading]) -> tuple[TagReading, TagReading] | None:
    """Two clearly different tag numbers among one slot's readings, or None.

    `readings` are the slot's cleaned readings, after the other codes were set aside. Two values
    from the same photo are one tag read twice (the scan and the read), not two tags. A pair that
    could be one tag misread (1-2 characters apart, with a vision read) is not counted either.
    """
    for i, first in enumerate(readings):
        for second in readings[i + 1:]:
            if first.photo == second.photo or first.matches(second):
                continue
            both_decoded = first.source == DECODE and second.source == DECODE
            if not both_decoded and is_near_miss(first.value, second.value):
                continue
            return first, second
    return None


def _src(r: TagReading) -> str:
    return f"{r.value} ({r.source}, {r.photo})"


def _closest(tagging: list[TagReading], audit: list[TagReading]):
    def key(pair):
        diff = digit_difference(pair[0].value, pair[1].value)
        return (diff if diff is not None else 99, 0 if pair[1].source == DECODE else 1)

    return min(((t, a) for t in tagging for a in audit), key=key)


def _mismatch(t_value: str, a_value: str, *, registered: bool = False) -> str:
    if registered:
        return (
            f"The tag number does not match: the registered tag number is {t_value}, "
            f"but the audit photos show {a_value}."
        )
    return (
        f"The tag number does not match: the tagging photos show {t_value}, "
        f"but the audit photos show {a_value}."
    )


def _near_miss_reason(t_value: str, a_value: str, *, registered: bool = False) -> str:
    diff = digit_difference(t_value, a_value)
    words = "one character" if diff == 1 else "two characters"
    if registered:
        return (
            f"The tag number in the audit photos ({a_value}) differs from the registered tag number "
            f"({t_value}) by {words}. Please check the tag."
        )
    return (
        f"The tag numbers differ by {words}: {t_value} in the tagging photos and {a_value} in the "
        f"audit photos. Please check the tag."
    )


def _two_numbers_reason(slot: str, number: str, printed: str) -> str:
    other = "audit" if slot == "tagging" else "tagging"
    return (
        f"The tag has two numbers. The {slot} photos show {number} and {printed}, but only {printed} could be "
        f"read in the {other} photos. Please check the tag."
    )


def decide_tag_number(
    tagging: list[TagReading],
    audit: list[TagReading],
    *,
    registered: str | None,
    tagging_tag_visible: bool,
    audit_tag_visible: bool,
) -> TagDecision:
    """The tag number check. The number of a QR code is used in place of another number that Gemini
    read on the same tag; everything else is decided in `_decide`."""
    registered = (registered or "").strip() or None

    def decide(t, a):
        return _decide(
            t, a, registered=registered,
            tagging_tag_visible=tagging_tag_visible, audit_tag_visible=audit_tag_visible,
        )

    new_tagging, t_qr = use_qr_numbers(tagging, registered)
    new_audit, a_qr = use_qr_numbers(audit, registered)
    decision = decide(new_tagging, new_audit)
    if not t_qr and not a_qr:
        return decision
    decision.detail = f"QR number used in place of the read: tagging={t_qr} audit={a_qr} | {decision.detail}"

    if t_qr and a_qr:
        # The same QR number beside clearly different printed numbers: it can be a sticker that is
        # the same on every asset. Never a PASS, unless it is the registered TagNumber.
        if decision.status == PASS and t_qr[0] != registered and not _same_or_misread(t_qr[1], a_qr[1]):
            decision.status = REVIEW
            decision.reason = (
                f"The number {t_qr[0]} is the same in the tagging photos and the audit photos, but another number "
                f"on the tag is different: {t_qr[1]} in the tagging photos and {a_qr[1]} in the audit photos. "
                f"Please check the tag."
            )
            decision.detail += " -> the printed numbers differ -> REVIEW"
        return decision

    if decision.status != FAIL:
        return decision
    # The QR code was scanned at one time only. The printed numbers alone never pass the tag.
    printed = decide(tagging, audit)
    if printed.status == PASS:
        slot, (number, value) = ("tagging", t_qr) if t_qr else ("audit", a_qr)
        decision.status = REVIEW
        decision.reason = _two_numbers_reason(slot, number, value)
        decision.detail += " -> only the printed numbers match -> REVIEW"
        return decision
    return printed if printed.status == REVIEW else decision


def _decide(
    tagging: list[TagReading],
    audit: list[TagReading],
    *,
    registered: str | None,
    tagging_tag_visible: bool,
    audit_tag_visible: bool,
) -> TagDecision:
    # Decoded values that are not the tag number (a maker's barcode) never decide the check.
    tagging, audit, other_codes = set_aside_in_both(tagging, audit, registered)
    tagging_all, audit_all = clean_readings(tagging), clean_readings(audit)
    tagging, audit = prefer_decode(tagging_all), prefer_decode(audit_all)
    vision_slots = [
        slot for slot, reads in (("tagging", tagging), ("audit", audit))
        if not any(r.source == DECODE for r in reads)
    ]
    detail_base = (
        f"tagging={[ _src(r) for r in tagging_all ]} audit={[ _src(r) for r in audit_all ]}"
        + (f" registered={registered}" if registered else "")
        + (f" other codes set aside={[ _src(r) for r in other_codes ]}" if other_codes else "")
    )
    # Shown when no number was read in the tagging photos: never an empty value.
    unread_tagging = "Not readable" if tagging_tag_visible else NO_TAG_SHOWN

    # 1. Two different tag numbers in one slot: its photos do not show one asset's tag. The audit
    #    slot comes first, because the auditor can fix it.
    for slot, reads in (("audit", audit_all), ("tagging", tagging_all)):
        pair = two_tags(reads)
        if pair is None:
            continue
        both = f"{pair[0].value} and {pair[1].value}"
        if slot == "audit":
            reason = (
                f"The audit photos show two different tag numbers ({both}). "
                f"Upload photos of one asset only."
            )
            shown_t, shown_a = (tagging[0].value if tagging else unread_tagging), both
        else:
            reason = (
                f"The tagging photos show two different tag numbers ({both}). "
                f"The tagging record of this asset needs to be corrected."
            )
            shown_t, shown_a = both, (audit[0].value if audit else None)
        return TagDecision(
            FAIL, shown_t, shown_a, reason,
            f"{detail_base} -> two tag numbers in the {slot} photos: {_src(pair[0])}, {_src(pair[1])} -> FAIL",
            vision_slots=vision_slots,
        )

    # 2. Nothing read at audit: the auditor can fix this. When the tagging photos show no tag
    #    either, one sentence says both.
    if not audit:
        no_tagging_tag = not tagging and not tagging_tag_visible
        if audit_tag_visible:
            reason = AUDIT_TAG_UNREADABLE_NO_TAGGING_TAG if no_tagging_tag else AUDIT_TAG_UNREADABLE
            shown = "Not readable"
        else:
            reason = NO_TAG_EITHER if no_tagging_tag else NO_AUDIT_TAG
            shown = NO_TAG_SHOWN
        shown_t = tagging[0].value if tagging else unread_tagging
        return TagDecision(
            FAIL, shown_t, shown, reason,
            f"{detail_base} -> nothing read at audit"
            + (", no tag visible at tagging" if no_tagging_tag else "") + " -> FAIL",
            rereadable=audit_tag_visible, vision_slots=vision_slots,
        )

    # 3. No tag at all in the tagging photos: there is nothing to compare the audit tag with.
    if not tagging and not tagging_tag_visible:
        return TagDecision(
            FAIL, NO_TAG_SHOWN, audit[0].value, NO_TAGGING_TAG,
            f"{detail_base} -> no tag visible at tagging -> FAIL",
            vision_slots=vision_slots,
        )

    # 4. A registered number is the reference when it is sent.
    if registered:
        audit_ok = [a for a in audit if a.matches_registered(registered)]
        if audit_ok:
            a = audit_ok[0]
            if not tagging:
                return TagDecision(
                    PASS, "Not readable", a.value,
                    "The tag number in the audit photos matches the registered tag number. "
                    "The tag in the tagging photos could not be read.",
                    f"{detail_base} -> audit {_src(a)} = registered, tagging unread -> PASS",
                    vision_slots=vision_slots,
                )
            tagging_ok = [t for t in tagging if t.matches_registered(registered) or t.matches(a)]
            if tagging_ok:
                return TagDecision(
                    PASS, tagging_ok[0].value, a.value,
                    "The tag number is the same in the tagging photos and the audit photos, "
                    "and it matches the registered tag number.",
                    f"{detail_base} -> {_src(tagging_ok[0])} = {_src(a)} = registered -> PASS",
                    vision_slots=vision_slots,
                )
            t = tagging[0]
            return TagDecision(
                REVIEW, t.value, a.value,
                f"The tag number in the audit photos matches the registered tag number {registered}, "
                f"but the tagging photos show {t.value}. Please check the tagging record of this asset.",
                f"{detail_base} -> audit = registered, tagging differs -> REVIEW",
                rereadable=t.source == VISION, vision_slots=vision_slots,
            )
        # The audit tag does not match the registered number.
        a = min(audit, key=lambda r: digit_difference(r.value, registered) or 99)
        shown_t = tagging[0].value if tagging else "Not readable"
        if a.source == VISION and is_near_miss(a.value, registered):
            return TagDecision(
                REVIEW, shown_t, a.value,
                _near_miss_reason(registered, a.value, registered=True),
                f"{detail_base} -> audit {_src(a)} near miss of registered -> REVIEW",
                rereadable=True, vision_slots=vision_slots,
            )
        return TagDecision(
            FAIL, shown_t, a.value,
            _mismatch(registered, a.value, registered=True),
            f"{detail_base} -> audit {_src(a)} != registered -> FAIL",
            rereadable=a.source == VISION, vision_slots=vision_slots,
        )

    # 5. No registered number: compare the two slots.
    if not tagging:
        # The tag is visible in the tagging photos, but its number could not be read. Those photos
        # come from the tagging record and cannot be retaken, so this is a REVIEW.
        return TagDecision(
            REVIEW, "Not readable", audit[0].value, TAGGING_TAG_UNREADABLE,
            f"{detail_base} -> nothing read at tagging -> REVIEW",
            rereadable=True, vision_slots=vision_slots,
        )

    for t in tagging:
        for a in audit:
            if t.matches(a):
                return TagDecision(
                    PASS, t.value, a.value,
                    "The tag number is the same in the tagging photos and the audit photos.",
                    f"{detail_base} -> {_src(t)} = {_src(a)} -> PASS",
                    vision_slots=vision_slots,
                )

    t, a = _closest(tagging, audit)
    if t.source == DECODE and a.source == DECODE:
        return TagDecision(
            FAIL, t.value, a.value, _mismatch(t.value, a.value),
            f"{detail_base} -> decode {t.value} != decode {a.value} -> FAIL",
            vision_slots=vision_slots,
        )
    if is_near_miss(t.value, a.value):
        return TagDecision(
            REVIEW, t.value, a.value, _near_miss_reason(t.value, a.value),
            f"{detail_base} -> {_src(t)} vs {_src(a)} near miss with a vision read -> REVIEW",
            rereadable=True, vision_slots=vision_slots,
        )
    return TagDecision(
        FAIL, t.value, a.value, _mismatch(t.value, a.value),
        f"{detail_base} -> {_src(t)} vs {_src(a)} clearly different -> FAIL",
        rereadable=True, vision_slots=vision_slots,
    )
