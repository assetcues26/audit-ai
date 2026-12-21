"""The final message (optional, GEMINI_FINAL_MESSAGE_ENABLED): Gemini writes `msg`.

After the verdict, one small text-only call (no photos) gets the checks that did not pass, each
with its reason, and writes one message for the end user. The verdict, the statuses and every
check's own reason stay as the code decided them: only `msg` is replaced.

The call runs only for a FAIL or REVIEW that is not a processing error. It gets one attempt.
The code message is kept when the call fails, when the reply is empty, or when the reply has a
number that is not in the facts it was given.
"""

from __future__ import annotations

import json
import logging
import re

from app.core import config
from app.core.constants import CHECK_KEYS, FAIL, PASS, REASON_CHECKS_INCOMPLETE, REVIEW
from app.prompts.loader import load_prompt
from app.services.gemini_client import GeminiResult, call_json
from app.utils.text import as_sentence, clean_str, to_safe_text

logger = logging.getLogger("audit")

FINAL_MESSAGE_MAX_OUTPUT_TOKENS = 512
FINAL_MESSAGE_MAX_CHARS = 700

# What each check is about, in plain words (the message never names a check key).
_ABOUT = {
    "tagnumber": "the tag number",
    "tagposition": "where the tag is on the asset",
    "tagtamper": "the tag label",
    "assetmatch": "whether it is the same asset",
    "brandmodel": "the brand",
    "assetcondition": "the condition of the asset",
    "assetname": "the registered asset name",
    "recapture": "photos taken of a screen or a printout",
}
_NUMBER_RE = re.compile(r"\d{4,}")


def wants_final_message(response: dict) -> bool:
    """True when the final message call should run for this response."""
    return (
        config.GEMINI_FINAL_MESSAGE_ENABLED
        and response.get("finalverdict") != PASS
        and bool(response.get("msg"))
        and REASON_CHECKS_INCOMPLETE not in (response.get("finalverdict_reason") or [])
    )


def _seen(value):
    """What a check shows for one time, as plain text (the condition check holds an object)."""
    if isinstance(value, dict):
        return value.get("summary")
    return value


def build_facts(response: dict) -> dict:
    """The facts the call gets: the verdict, and every check that did not pass."""
    problems = []
    checks = response.get("checks") or {}
    for key in CHECK_KEYS:
        check = checks.get(key)
        if not check or check.get("status") not in (REVIEW, FAIL):
            continue
        problems.append({
            "about": _ABOUT[key],
            "result": check["status"],
            "tagging_photos": _seen(check.get("tagging")),
            "audit_photos": _seen(check.get("audit")),
            "reason": check.get("reason"),
        })
    return {
        "final_verdict": response.get("finalverdict"),
        "problems": problems,
        "photo_problems": list(response.get("upload_issues") or []),
    }


def _validate(data: dict) -> None:
    if not isinstance(data.get("message"), str) or not data["message"].strip():
        raise ValueError("the reply has no 'message' text")


def _usable(message: str | None, facts_text: str) -> bool:
    """A message can be used when it is long enough to say something and every number in it
    (a tag number, a serial number) is one of the numbers it was given."""
    if not message or len(message) < 20:
        return False
    return all(number in facts_text for number in _NUMBER_RE.findall(message))


async def write_final_message(response: dict) -> tuple[GeminiResult, str | None]:
    """Ask Gemini for the final message. Returns (result, message); message is None when the code
    message must be kept."""
    facts_text = json.dumps(build_facts(response), indent=2, ensure_ascii=True)
    result = await call_json(
        "final_message", load_prompt("final_message.md") + "\n\n" + facts_text, [],
        max_output_tokens=FINAL_MESSAGE_MAX_OUTPUT_TOKENS, validate=_validate, max_attempts=1,
    )
    if not result.ok:
        logger.warning("final message call failed: the code message is kept")
        return result, None
    message = clean_str(result.data.get("message"), FINAL_MESSAGE_MAX_CHARS)
    message = to_safe_text(as_sentence(message)) if message else None
    if not _usable(message, facts_text):
        logger.warning("final message not usable (empty, or a number that was not given): the code message is kept")
        return result, None
    return result, message
