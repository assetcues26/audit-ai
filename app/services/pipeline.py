"""One audit, end to end.

1. Prepare the photos (resize, blank check, fingerprint) and start zxing in the background.
   When every photo of a time is black or blank, steps 2, 3 and 5 are skipped: no Gemini call is
   made, and the verdict fails every check with one sentence.
2. The audit call: ONE Gemini call that gets every usable photo and answers everything
   (services/single_call.py). The recapture check runs alongside it when
   RECAPTURE_DETECTION_ENABLED is on.
3. Wait for zxing (at most BARCODE_SCAN_WAIT_SEC more, and at most BARCODE_SECOND_SCAN_WAIT_SEC for
   the second scan of enlarged photos), decide the tag number in code, optional
   tag re-read. A tag number that would pass but was not scanned is read again from the photos of
   that time alone (services/tag_confirm.py).
4. The verdict (code).
5. Optional: Gemini writes the final message (GEMINI_FINAL_MESSAGE_ENABLED).
6. Logs; the debug record when AUDIT_DEBUG_FILE_ENABLED is on.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime

from app.core import config
from app.core.constants import AUDIT, PASS, SHOWS_TAG, SLOTS, TAGGING
from app.core.exceptions import AuditTimeout, RequestError
from app.core.models import AuditRequest, photo_count_words
from app.services.barcode_scan import scan_enlarged_photos, scan_photos
from app.services.final_message import wants_final_message, write_final_message
from app.services.image_hash import find_repeated_photos, find_reused_photos
from app.services.image_prep import Photo, prepare_photo
from app.services.recapture import check_recapture, reread_tag
from app.services.single_call import run_audit_call
from app.services.tag_confirm import look_at_tag
from app.services.tag_logic import VISION, TagReading, is_tag_like, numbers_match
from app.services.verdict import AuditContext, build_response, decide_tags, drop_tag_answers
from app.utils.debug_file import debug_path
from app.utils.logging_utils import set_audit_log_id, step
from app.utils.text import sanitize_output
from app.utils.token_usage import AuditUsage, start_audit_usage

logger = logging.getLogger("audit")


def _photos_from_request(req: AuditRequest) -> list[Photo]:
    photos = []
    for raw in [*req.tagging, *req.audit]:
        photos.append(Photo(slot=raw.slot, number=raw.number, original=raw.data, open_error=raw.error))
    return photos


def _require_readable(photos: list[Photo]) -> None:
    for slot in SLOTS:
        if not any(p.opened for p in photos if p.slot == slot):
            when = "at tagging time" if slot == TAGGING else "at audit time"
            raise RequestError(
                f"None of the {slot} images could be opened. "
                f"Upload {photo_count_words(slot)} readable photos taken {when}."
            )


def _blank_slots(photos: list[Photo]) -> list[str]:
    """The times with no photo that can be sent: every photo is black or blank (or could not be
    opened). Nothing at such a time can be compared (docs/AUDIT_LOGIC.md section 4)."""
    return [slot for slot in SLOTS if not any(p.sendable for p in photos if p.slot == slot)]


def _reread_photo(ctx: AuditContext, slot: str) -> Photo | None:
    """The photo of a slot to read again: one in which the audit call saw a tag, a tag close-up
    first."""
    candidates = [p for p in ctx.photos if p.slot == slot and p.sendable and (p.seen or {}).get("tag_number")]
    if not candidates:
        return None
    return next((p for p in candidates if p.shows == SHOWS_TAG), candidates[0])


async def _maybe_reread(ctx: AuditContext, timings: dict) -> list:
    """The optional tag re-read (TAG_REREAD_ENABLED). Returns the Gemini results, for the debug file."""
    decision = ctx.tag_decision
    if not config.TAG_REREAD_ENABLED or decision is None or decision.status == PASS or not decision.rereadable:
        return []
    picks = [(slot, _reread_photo(ctx, slot)) for slot in decision.vision_slots]
    picks = [(slot, photo) for slot, photo in picks if photo is not None]
    if not picks:
        return []
    with step("reread", timings):
        results = await asyncio.gather(*(reread_tag(photo) for _, photo in picks))
    for (slot, photo), (_result, numbers) in zip(picks, results):
        ctx.reread.setdefault(slot, []).extend(TagReading(n, VISION, photo.name) for n in numbers)
    ctx.tag_decision = decide_tags(ctx)
    logger.info(f"tag re-read: {ctx.tag_decision.detail}")
    return [result for result, _numbers in results]


async def _confirm_tag_numbers(ctx: AuditContext, timings: dict) -> None:
    """A tag number that Gemini read, and that was not scanned, passes only when it is read again from
    the photos of that time alone (TAG_CONFIRM_ENABLED). Nothing is asked when both tags were scanned,
    or when the tag number does not pass anyway.
    """
    decision = ctx.tag_decision
    if not config.TAG_CONFIRM_ENABLED or decision is None or decision.status != PASS:
        return
    claimed = {TAGGING: decision.tagging, AUDIT: decision.audit}
    slots = [
        slot for slot in decision.vision_slots
        if is_tag_like(claimed[slot])
        and not any(numbers_match(claimed[slot], r.value, exact=False) for r in ctx.reread.get(slot, []))
    ]
    if not slots:
        return
    with step("tag_confirm", timings):
        looks = await asyncio.gather(*(
            look_at_tag(slot, [p for p in ctx.photos if p.slot == slot and p.sendable], claimed[slot])
            for slot in slots
        ))
    for slot, look in zip(slots, looks):
        ctx.looks[slot] = look
        if look.result.ok and not look.confirmed:
            drop_tag_answers(ctx, slot)
        outcome = "confirmed" if look.confirmed else "NOT confirmed" if look.result.ok else "call failed"
        logger.info(
            f"tag confirm {slot}: {look.claimed} was read, not scanned. These photos alone: "
            f"tag visible={look.visible} numbers={[r.value for r in look.readings]} -> {outcome}"
        )
    ctx.tag_decision = decide_tags(ctx)


def _call_debug(result) -> dict | None:
    if result is None:
        return None
    record = result.record
    return {
        "prompt": result.prompt_text,
        "reply": result.data if result.data is not None else result.raw_text,
        "error": result.error,
        "attempts_log": result.attempts_log,
        "tokens": None if record is None else {
            "input": record.input_tokens, "output": record.output_tokens,
            "thinking": record.thinking_tokens, "cached": record.cached_tokens,
        },
        "ms": None if record is None else record.ms,
        "attempts": None if record is None else record.attempts,
        "model": None if record is None else record.model,
    }


def _photo_debug(p: Photo) -> dict:
    return {
        "id": p.short_id,
        "name": p.name,
        "original": f"{p.original_size[0]}x{p.original_size[1]}, {p.original_kb} KB" if p.original_size else None,
        "resized": f"{p.resized_size[0]}x{p.resized_size[1]}" if p.resized_size else None,
        "open_error": p.open_error,
        "blank": p.blank_reason,
        "seen": p.seen,
        "zxing": [f"{c['format']}={c['value']}" for c in p.codes],
    }


async def run_audit(req: AuditRequest) -> tuple[dict, dict | None]:
    """Run one audit. Returns (response, debug record or None).

    Raises RequestError for a 400, and AuditTimeout when the audit takes longer than
    AUDIT_TIME_LIMIT_SEC.
    """
    audit_id = f"audit-{uuid.uuid4().hex[:8]}"
    set_audit_log_id(audit_id)
    usage = start_audit_usage()
    limit = config.AUDIT_TIME_LIMIT_SEC
    try:
        return await asyncio.wait_for(_run_audit(req, audit_id, usage), timeout=limit if limit > 0 else None)
    except asyncio.TimeoutError:
        logger.error(f"audit stopped: not finished within {limit:g} seconds (AUDIT_TIME_LIMIT_SEC)")
        raise AuditTimeout() from None


async def _run_audit(req: AuditRequest, audit_id: str, usage: AuditUsage) -> tuple[dict, dict | None]:
    started = time.perf_counter()
    timings: dict[str, int] = {}
    recapture_on = config.RECAPTURE_DETECTION_ENABLED
    final_message_on = config.GEMINI_FINAL_MESSAGE_ENABLED
    logger.info(
        f"audit start: {len(req.tagging)} tagging + {len(req.audit)} audit photos, "
        f"CustomerId={req.customer_id if req.customer_id is not None else '-'}, "
        f"AssetName={'yes' if req.asset_name else 'no'}, "
        f"AssetDescription={'yes' if req.asset_description else 'no'}, "
        f"TagNumber={'yes' if req.tag_number else 'no'}, "
        f"recapture check={'on' if recapture_on else 'off'}, "
        f"final message by Gemini={'on' if final_message_on else 'off'}"
    )

    photos = _photos_from_request(req)
    with step("prep", timings):
        await asyncio.gather(*(asyncio.to_thread(prepare_photo, p) for p in photos if p.open_error is None))
    _require_readable(photos)

    blank_slots = _blank_slots(photos)
    if blank_slots:
        # Nothing at that time can be compared: no Gemini call, and no zxing scan, reused-photo
        # check, recapture check or tag re-read. The verdict fails every check in code.
        logger.warning(
            f"every {' and every '.join(blank_slots)} photo is black or blank: no Gemini call, the audit fails"
        )
        ctx, reread_results = AuditContext(req=req, photos=photos, blank_slots=blank_slots), []
    else:
        ctx, reread_results = await _run_calls(req, photos, timings, recapture_on)

    with step("verdict", timings):
        response, decisions = build_response(ctx)

    # Optional: Gemini writes the final message. Only `msg` changes; the code message is the fallback.
    # Never after a blank time: that audit makes no Gemini call at all.
    final_message = None
    if not blank_slots and wants_final_message(response):
        code_msg = response["msg"]
        with step("final_message", timings):
            message_result, message = await write_final_message(response)
        if message:
            response["msg"] = message
        final_message = {**(_call_debug(message_result) or {}), "code_msg": code_msg, "used": bool(message)}

    total_ms = int((time.perf_counter() - started) * 1000)
    timings["total"] = total_ms
    totals = usage.totals()
    for key, line in decisions.items():
        logger.info(f"decision {key}: {line}")
    logger.info(
        f"audit done: {response['finalverdict']} {response['finalverdict_reason']} | "
        f"{total_ms} ms | calls={totals['llm_calls']} in={totals['input_tokens']} "
        f"out={totals['output_tokens']} thinking={totals['thinking_tokens']}"
    )

    # Technical block at the end of every response: the id in the logs, step times, token use.
    response["request_id"] = sanitize_output(audit_id)
    response["timings_ms"] = dict(timings)
    response["llm_usage"] = {
        "llm_calls": totals["llm_calls"],
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "calls": [
            {"label": c.label, "input_tokens": c.input_tokens, "output_tokens": c.output_tokens, "ms": c.ms}
            for c in usage.calls
        ],
    }

    debug = None
    if config.AUDIT_DEBUG_FILE_ENABLED:
        now = datetime.now()
        debug = {
            "audit_id": audit_id,
            "time": now.isoformat(timespec="seconds"),
            "path": str(debug_path(audit_id, now)),
            "request": {
                "tagging_photos": len(req.tagging),
                "audit_photos": len(req.audit),
                "CustomerId": req.customer_id,
                "AssetName": req.asset_name,
                "AssetDescription": req.asset_description,
                "TagNumber": req.tag_number,
                "recapture_detection": recapture_on,
                "final_message_by_gemini": final_message_on,
                "model": config.GEMINI_MODEL_NAME,
                "photo_media_resolution": config.PHOTO_MEDIA_RESOLUTION,
                "condition_detail_level": config.CONDITION_DETAIL_LEVEL,
            },
            "photos": [_photo_debug(p) for p in photos],
            "blank_slots": blank_slots,
            "reused_photos": [
                {"audit": a.short_id, "tagging": t.short_id, "distance": d} for a, t, d in ctx.reused
            ],
            "repeated_photos": [
                {"photo": later.short_id, "same_as": earlier.short_id, "distance": d}
                for later, earlier, d in ctx.repeated
            ],
            "audit_call": _call_debug(ctx.result),
            "recapture": None if ctx.recapture is None else {
                "calls": [_call_debug(r) for r in ctx.recapture.results],
                "flagged": [
                    {"photo": f["photo"].short_id, "cues": f["cues"], "confidence": f["confidence"], "reason": f["reason"]}
                    for f in ctx.recapture.flagged
                ],
            },
            "tag_reread": {
                "readings": {slot: [f"{r.value} ({r.photo})" for r in reads] for slot, reads in ctx.reread.items()},
                "calls": [_call_debug(r) for r in reread_results],
            },
            "tag_confirm": [
                {
                    "slot": slot, "claimed": look.claimed, "tag_visible": look.visible,
                    "numbers": [f"{r.value} ({r.photo})" for r in look.readings], "confirmed": look.confirmed,
                    **(_call_debug(look.result) or {}),
                }
                for slot, look in ctx.looks.items()
            ],
            "final_message": final_message,
            "decisions": decisions,
            "response": response,
            "timings_ms": timings,
            "gemini_calls": usage.as_list(),
            "totals": {**totals, "ms": total_ms},
        }
    return response, debug


async def _run_calls(
    req: AuditRequest, photos: list[Photo], timings: dict, recapture_on: bool
) -> tuple[AuditContext, list]:
    """Steps 1 to 3 when every time has a photo to send: zxing, the reused-photo and repeated-photo
    checks, the audit call (with the recapture check), the tag number, the optional re-read and the
    tag confirmation.

    Returns the context for the verdict, and the re-read calls for the debug file.
    """
    reused = find_reused_photos(photos)
    repeated = find_repeated_photos(photos)  # the same photo twice in one time: a note only

    scan_task = asyncio.create_task(scan_photos(photos))
    second_scan = (
        asyncio.create_task(scan_enlarged_photos(photos, scan_task))
        if config.BARCODE_SECOND_SCAN_WAIT_SEC > 0 else None
    )
    recapture_task = asyncio.create_task(check_recapture(photos)) if recapture_on else None

    # The audit call: every photo that could be opened and is not blank, sent once.
    sendable = [p for p in photos if p.sendable]
    with step("gemini", timings):
        outcome = await run_audit_call(req, sendable)
    answered = time.monotonic()
    if outcome.result is not None and not outcome.ok:
        logger.warning("audit call failed: no check that needs Gemini can be completed")
    logger.info(
        "photos: " + ", ".join(
            f"{p.short_id}={p.shows or ('not sent' if not p.sendable else 'no answer')}"
            + (f" tag={p.seen['tag_number']}" if p.seen and p.seen.get("tag_number") else "")
            for p in photos
        )
    )

    recapture = None
    if recapture_task is not None:
        with step("recapture_wait", timings):
            recapture = await recapture_task

    with step("zxing_wait", timings):
        try:
            await asyncio.wait_for(asyncio.shield(scan_task), timeout=config.BARCODE_SCAN_WAIT_SEC)
        except asyncio.TimeoutError:
            logger.warning(f"zxing still running after {config.BARCODE_SCAN_WAIT_SEC}s: using what it found so far")
        except Exception as e:
            logger.warning(f"zxing scan failed: {e}")
        if second_scan is not None:
            left = max(0.0, config.BARCODE_SECOND_SCAN_WAIT_SEC - (time.monotonic() - answered))
            try:
                await asyncio.wait_for(second_scan, timeout=left)
            except asyncio.TimeoutError:
                logger.info(f"second zxing scan stopped after {config.BARCODE_SECOND_SCAN_WAIT_SEC:g}s: not used")
            except Exception as e:
                logger.warning(f"second zxing scan failed: {e}")

    ctx = AuditContext(
        req=req, photos=photos, result=outcome.result, reply=outcome.reply,
        recapture=recapture, reused=reused, repeated=repeated,
    )
    ctx.tag_decision = decide_tags(ctx)
    reread_results = await _maybe_reread(ctx, timings)
    await _confirm_tag_numbers(ctx, timings)
    return ctx, reread_results
