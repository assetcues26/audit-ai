"""Async Gemini client.

How every call behaves:
- temperature 0, JSON replies (response_mime_type=application/json);
- a reply that is not valid JSON (or not the expected shape) is retried WITH a corrective note,
  because at temperature 0 the identical prompt returns the identical broken reply;
- transport errors and timeouts retry unchanged, with a longer wait on 429 / quota errors;
- cost protection (calls per minute/hour/day) and a circuit breaker;
- dangerous keys are removed from every reply.
Also: a process-wide cap on concurrent calls (MAX_CONCURRENT_GEMINI_CALLS), and every call
is recorded (tokens, time, attempts, error) for the logs and the debug file.

Tests replace `_generate` with a fake, so no API key or network is needed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from app.core import config
from app.core.constants import DANGEROUS_RESPONSE_KEYS
from app.prompts.loader import load_prompt
from app.utils.token_usage import CallRecord, extract_gemini_usage, record_call

logger = logging.getLogger("audit")


@dataclass
class ImagePart:
    """One photo sent to Gemini. `label` is written in front of it unless empty."""

    label: str
    data: bytes


@dataclass
class GeminiResult:
    label: str
    data: dict | None = None
    error: str | None = None
    prompt_text: str = ""
    raw_text: str = ""
    record: CallRecord | None = None
    attempts_log: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.data is not None and self.error is None


# --- cost protection and circuit breaker---------------------------
_lock = threading.Lock()
_usage = {"day": None, "hour": None, "minute": None, "daily": 0, "hourly": 0, "minutely": 0}
_breaker = {"failures": 0, "opened_at": 0.0, "open": False}


def _check_limits() -> None:
    with _lock:
        now = datetime.now()
        if _usage["day"] != now.day:
            _usage["day"], _usage["daily"] = now.day, 0
        if _usage["hour"] != now.hour:
            _usage["hour"], _usage["hourly"] = now.hour, 0
        if _usage["minute"] != now.minute:
            _usage["minute"], _usage["minutely"] = now.minute, 0
        if _usage["daily"] >= config.MAX_CALLS_PER_DAY:
            raise RuntimeError("DAILY API LIMIT EXCEEDED - COST PROTECTION ACTIVATED")
        if _usage["hourly"] >= config.MAX_CALLS_PER_HOUR:
            raise RuntimeError("HOURLY API LIMIT EXCEEDED - COST PROTECTION ACTIVATED")
        if _usage["minutely"] >= config.MAX_CALLS_PER_MINUTE:
            raise RuntimeError("MINUTE API LIMIT EXCEEDED - COST PROTECTION ACTIVATED")
        if _breaker["open"]:
            if time.time() - _breaker["opened_at"] > config.CIRCUIT_BREAKER_TIMEOUT_SEC:
                _breaker["open"], _breaker["failures"] = False, 0
            else:
                raise RuntimeError("CIRCUIT BREAKER OPEN - API calls suspended")
        _usage["daily"] += 1
        _usage["hourly"] += 1
        _usage["minutely"] += 1


def _record_failure() -> None:
    with _lock:
        _breaker["failures"] += 1
        if _breaker["failures"] >= config.CIRCUIT_BREAKER_THRESHOLD:
            _breaker["open"], _breaker["opened_at"] = True, time.time()


def _record_success() -> None:
    with _lock:
        _breaker["failures"] = 0


def reset_limits_for_tests() -> None:
    with _lock:
        _usage.update({"day": None, "hour": None, "minute": None, "daily": 0, "hourly": 0, "minutely": 0})
        _breaker.update({"failures": 0, "opened_at": 0.0, "open": False})


async def _sleep(seconds: float) -> None:
    """Retry wait (replaced in tests so they run instantly)."""
    await asyncio.sleep(seconds)


# --- concurrency cap ---------------------------------------------------------------------------
_semaphores: dict[int, asyncio.Semaphore] = {}


def _semaphore() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = _semaphores.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(max(1, config.MAX_CONCURRENT_GEMINI_CALLS))
        _semaphores[loop_id] = sem
    return sem


# --- the SDK call (replaced by a fake in tests) ------------------------------------------------
_client = None
_client_lock = threading.Lock()


def _get_client():
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                if not config.GEMINI_API_KEY:
                    raise RuntimeError("GEMINI_API_KEY is not set")
                from google import genai

                _client = genai.Client(api_key=config.GEMINI_API_KEY)
    return _client


def warm_up() -> None:
    """Load Google's library and make the client. Called once, when the server starts.

    Loading takes about 2 seconds on a PC and longer on a small server. Without this, the first
    audit after every server start waits for it. No Gemini call is made here. A problem never stops
    the server: the first audit then tries again and reports it.
    """
    started = time.perf_counter()
    try:
        from google.genai import types  # noqa: F401  (`_generate` uses it)

        _get_client()
    except Exception as e:  # only the type is logged, never the text of the error
        logger.warning(f"gemini: not ready at server start ({type(e).__name__}); the first audit tries again")
        return
    logger.info(f"gemini: ready at server start, loaded in {int((time.perf_counter() - started) * 1000)} ms")


async def _generate(
    label: str, model: str, parts: list, max_output_tokens: int, media_resolution: str | None = None,
    timeout_sec: float | None = None,
) -> tuple[str, dict]:
    """One real Gemini call. Returns (reply text, token usage).

    `media_resolution` (LOW, MEDIUM or HIGH) sets the photo detail level; None leaves Gemini's default.
    `timeout_sec` is the time limit of this call; None uses GEMINI_CALL_TIMEOUT_SEC.
    """
    from google.genai import types

    contents: list[Any] = []
    for part in parts:
        if isinstance(part, ImagePart):
            if part.label:
                contents.append(f"{part.label}:")
            contents.append(types.Part.from_bytes(data=part.data, mime_type="image/jpeg"))
        else:
            contents.append(str(part))
    extra: dict[str, Any] = {}
    if media_resolution:
        level = getattr(getattr(types, "MediaResolution", None), f"MEDIA_RESOLUTION_{media_resolution}", None)
        if level is not None:
            extra["media_resolution"] = level
        else:
            logger.warning(f"{label}: unknown photo detail level '{media_resolution}', using Gemini's default")
    gen_config = types.GenerateContentConfig(
        temperature=0,
        max_output_tokens=max_output_tokens,
        response_mime_type="application/json",
        http_options=types.HttpOptions(timeout=int(max(timeout_sec or config.GEMINI_CALL_TIMEOUT_SEC, 10) * 1000)),
        **extra,
    )
    response = await _get_client().aio.models.generate_content(
        model=model, contents=contents, config=gen_config
    )
    try:
        text = response.text or ""
    except Exception:  # a blocked reply has no text parts
        text = ""
    return text, extract_gemini_usage(response)


# --- reply parsing---------------------------------------------------
def parse_json_reply(text: str) -> dict:
    """The JSON object in a reply. Raises ValueError when there is none."""
    raw = (text or "").strip()
    if raw.startswith("```json"):
        raw = raw[7:]
    elif raw.startswith("```"):
        raw = raw[3:]
    if raw.endswith("```"):
        raw = raw[:-3]
    raw = raw.strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        if start == -1:
            raise ValueError("no JSON object in the reply")
        raw = raw[start:][: config.MAX_JSON_LENGTH]
        depth, end = 0, -1
        for i, ch in enumerate(raw):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end == -1:
            raise ValueError("the JSON object is cut off")
        try:
            parsed = json.loads(raw[:end])
        except json.JSONDecodeError as e:
            raise ValueError(f"invalid JSON: {e}") from e
    if not isinstance(parsed, dict):
        raise ValueError(f"expected a JSON object, got {type(parsed).__name__}")
    for key in [k for k in parsed if str(k).lower() in DANGEROUS_RESPONSE_KEYS]:
        del parsed[key]
    return parsed


def _prompt_text(parts: list) -> str:
    out = []
    for part in parts:
        if isinstance(part, ImagePart):
            out.append(f"{part.label}: [image]" if part.label else "[image]")
        else:
            out.append(str(part))
    return "\n".join(out)


def _is_rate_limit(error: str) -> bool:
    low = error.lower()
    return any(k in low for k in ("429", "rate limit", "rate_limit", "quota", "resource_exhausted", "resourceexhausted"))


def _is_permanent(error: Exception) -> bool:
    """Errors a retry cannot fix: a bad request, a bad key, an unknown model."""
    code = getattr(error, "code", None)
    if code in (400, 401, 403, 404):
        return True
    return isinstance(error, RuntimeError) and "GEMINI_API_KEY" in str(error)


async def call_json(
    label: str,
    instruction: str,
    images: list[ImagePart],
    *,
    max_output_tokens: int,
    validate: Callable[[dict], Any] | None = None,
    media_resolution: str | None = None,
    timeout_sec: float | None = None,
    max_attempts: int | None = None,
) -> GeminiResult:
    """Send one instruction plus photos (or no photo at all); return the parsed JSON reply, or an error.

    `validate` may raise ValueError for a reply of the wrong shape; it is then retried with the
    corrective note, like a reply that is not JSON.
    `media_resolution` (LOW, MEDIUM or HIGH) sets the photo detail level of this call; None
    leaves Gemini's default.
    `timeout_sec` is the time limit of each attempt of this call; None uses GEMINI_CALL_TIMEOUT_SEC.
    `max_attempts` is the most attempts of this call; None uses GEMINI_MAX_ATTEMPTS.
    """
    model = config.GEMINI_MODEL_NAME
    media_resolution = (media_resolution or "").strip().upper() or None
    max_tokens = max(64, min(max_output_tokens, config.GEMINI_MAX_OUTPUT_TOKENS))
    parts: list = [instruction, *images]
    result = GeminiResult(label=label, prompt_text=_prompt_text(parts))
    record = CallRecord(label=label, model=model, images=len(images))
    started = time.perf_counter()
    note_added = False
    attempts = max(1, max_attempts if max_attempts is not None else config.GEMINI_MAX_ATTEMPTS)

    for attempt in range(1, attempts + 1):
        record.attempts = attempt
        try:
            _check_limits()
        except RuntimeError as e:
            result.error = f"API_LIMIT_PROTECTION: {e}"
            break
        try:
            async with _semaphore():
                text, usage = await asyncio.wait_for(
                    _generate(label, model, parts, max_tokens, media_resolution, timeout_sec),
                    timeout=max(timeout_sec or config.GEMINI_CALL_TIMEOUT_SEC, 10) + 5,
                )
            record.input_tokens += usage.get("input_tokens", 0)
            record.output_tokens += usage.get("output_tokens", 0)
            record.thinking_tokens += usage.get("thinking_tokens", 0)
            record.cached_tokens += usage.get("cached_tokens", 0)
            result.raw_text = text
            data = parse_json_reply(text)
            if validate is not None:
                validate(data)
            result.data = data
            result.error = None
            _record_success()
            break
        except ValueError as e:
            result.error = f"INVALID_REPLY: {e}"
            result.attempts_log.append(f"attempt {attempt}: {result.error}")
            logger.warning(f"{label}: reply not usable ({e}); attempt {attempt}/{attempts}")
            if attempt < attempts:
                if not note_added:
                    parts = [*parts, load_prompt("json_reply_retry.md")]
                    note_added = True
                await _sleep(0.5 * attempt)
        except asyncio.TimeoutError:
            result.error = "API_FAILURE: timeout"
            result.attempts_log.append(f"attempt {attempt}: timeout")
            logger.warning(f"{label}: timeout; attempt {attempt}/{attempts}")
            if attempt < attempts:
                await _sleep(1.0 * attempt)
        except Exception as e:
            message = f"{type(e).__name__}: {e}"
            result.error = f"API_FAILURE: {message[:300]}"
            result.attempts_log.append(f"attempt {attempt}: {message[:300]}")
            logger.warning(f"{label}: call failed ({message[:200]}); attempt {attempt}/{attempts}")
            if _is_permanent(e):
                break
            if attempt < attempts:
                wait = 1.0 * attempt
                if _is_rate_limit(message):
                    match = re.search(r"try again in ([0-9.]+)s", message, re.IGNORECASE)
                    wait = max(float(match.group(1)) + 0.5, wait) if match else max(3.0 * (2 ** (attempt - 1)), 4.0)
                await _sleep(min(wait, 20.0))

    if result.error:
        _record_failure()
        record.error = result.error
    record.ms = int((time.perf_counter() - started) * 1000)
    result.record = record
    record_call(record)
    logger.info(
        f"gemini {label}: {record.ms} ms, in={record.input_tokens} out={record.output_tokens} "
        f"thinking={record.thinking_tokens} cached={record.cached_tokens} images={record.images} "
        f"attempts={record.attempts}" + (f" ERROR {result.error}" if result.error else "")
    )
    return result
