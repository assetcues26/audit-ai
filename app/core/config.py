"""Server settings, read from the environment (and from a local .env file when present).

Every setting here is set once on the server. The caller never sends them: a request carries
no flags. Code reads these as `config.NAME` at call time, so tests can change them with
monkeypatch.
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Load the local .env unless told not to (the test suite sets AUDIT_SKIP_DOTENV so a developer's
# .env never changes test results). Values already in the environment always win.
if not os.getenv("AUDIT_SKIP_DOTENV"):
    try:
        from dotenv import load_dotenv

        load_dotenv(PROJECT_ROOT / ".env", override=False)
    except ImportError:  # python-dotenv missing: rely on the real environment only
        pass


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip())
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)).strip())
    except ValueError:
        return default


def _str(name: str, default: str) -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


# --- Gemini ---------------------------------------------------------------------------------
GEMINI_API_KEY = _str("GEMINI_API_KEY", "")
GEMINI_MODEL_NAME = _str("GEMINI_MODEL_NAME", "gemini-3.1-flash-lite")
# Time limit of each attempt of the audit call: the one call that sees every photo and answers
# every question. It writes all the answers in one reply, so it gets longer than the other calls.
AUDIT_CALL_TIMEOUT_SEC = _float("AUDIT_CALL_TIMEOUT_SEC", 60.0)
# Time limit of each attempt of every other call (screen-photo check, tag re-read, final message).
GEMINI_CALL_TIMEOUT_SEC = _float("GEMINI_CALL_TIMEOUT_SEC", 30.0)
# Total attempts per call (first try + retries).
GEMINI_MAX_ATTEMPTS = _int("GEMINI_MAX_ATTEMPTS", 3)
# Upper limit for any single reply; each call asks for less (see the call sites).
GEMINI_MAX_OUTPUT_TOKENS = _int("GEMINI_MAX_OUTPUT_TOKENS", 8192)
# Photo detail level of the audit call: LOW, MEDIUM or HIGH. A lower level costs fewer tokens per
# photo, but the call reads the tag number and judges damage, so HIGH is the default.
PHOTO_MEDIA_RESOLUTION = _str("PHOTO_MEDIA_RESOLUTION", "HIGH").upper()
# The most Gemini calls running at once on one server process, across all audits.
MAX_CONCURRENT_GEMINI_CALLS = _int("MAX_CONCURRENT_GEMINI_CALLS", 8)
# Cost protection and circuit breaker.
MAX_CALLS_PER_MINUTE = _int("MAX_CALLS_PER_MINUTE", 2000)
MAX_CALLS_PER_HOUR = _int("MAX_CALLS_PER_HOUR", 10000)
MAX_CALLS_PER_DAY = _int("MAX_CALLS_PER_DAY", 100000)
CIRCUIT_BREAKER_THRESHOLD = _int("CIRCUIT_BREAKER_THRESHOLD", 15)
CIRCUIT_BREAKER_TIMEOUT_SEC = _int("CIRCUIT_BREAKER_TIMEOUT_SEC", 300)
MAX_JSON_LENGTH = 50000

# --- Final message --------------------------------------------------------------------------
# false (default): `msg` is built in code from the reasons of the checks that did not pass.
# true: after the verdict, one small text-only Gemini call (no photos) writes `msg` from those
# same reasons. It runs only for FAIL and REVIEW; if it fails, the code message is used.
GEMINI_FINAL_MESSAGE_ENABLED = _bool("GEMINI_FINAL_MESSAGE_ENABLED", False)

# --- Browser access (CORS) ------------------------------------------------------------------
# Web origins that may call this service from a browser page, separated by commas. "*" allows
# every origin (fine for local testing); list the real frontend origins in production.
CORS_ALLOW_ORIGINS = _str("CORS_ALLOW_ORIGINS", "*")

# --- Request limits -------------------------------------------------------------------------
MAX_TAGGING_IMAGES = 2
MAX_AUDIT_IMAGES = 3
MAX_IMAGE_MB = _int("MAX_IMAGE_MB", 10)
# The whole request (all photos together). 0 switches the limit off.
MAX_REQUEST_MB = _int("MAX_REQUEST_MB", 25)
# The longest one audit may take, from start to answer. 0 switches the limit off.
AUDIT_TIME_LIMIT_SEC = _float("AUDIT_TIME_LIMIT_SEC", 120.0)

# --- Photo preparation----------------------------------------------
IMAGE_MAX_EDGE = _int("IMAGE_MAX_EDGE", 896)
IMAGE_JPEG_QUALITY = _int("IMAGE_JPEG_QUALITY", 90)

# Blank-photo gate: shares of the frame, not averages.
BLANK_IMAGE_GATE_ENABLED = _bool("BLANK_IMAGE_GATE_ENABLED", True)
BLANK_IMAGE_DARK_LEVEL = _float("BLANK_IMAGE_DARK_LEVEL", 25)
BLANK_IMAGE_DARK_FRACTION = _float("BLANK_IMAGE_DARK_FRACTION", 0.85)
BLANK_IMAGE_FLAT_TOLERANCE = _float("BLANK_IMAGE_FLAT_TOLERANCE", 8)
BLANK_IMAGE_FLAT_FRACTION = _float("BLANK_IMAGE_FLAT_FRACTION", 0.95)

# --- Reused tagging photo -------------------------------------------------------------------
REUSED_PHOTO_CHECK_ENABLED = _bool("REUSED_PHOTO_CHECK_ENABLED", True)
# Fingerprint distance (out of 64) at or below which two photos count as the same picture.
# Kept very strict: a re-saved copy measures 0-2, a genuinely new photo is far higher.
REUSED_PHOTO_MAX_DISTANCE = _int("REUSED_PHOTO_MAX_DISTANCE", 2)

# --- zxing barcode scanner ------------------------------------------------------------------
BARCODE_DECODE_ENABLED = _bool("BARCODE_DECODE_ENABLED", True)
# The retry ladder (enhanced copies) is off by default: one normal scan per photo.
BARCODE_DECODE_ENHANCE_ENABLED = _bool("BARCODE_DECODE_ENHANCE_ENABLED", False)
# The longest we wait for zxing after the audit call has finished.
BARCODE_SCAN_WAIT_SEC = _float("BARCODE_SCAN_WAIT_SEC", 5.0)
# The longest we wait for the second scan (enlarged photos, only when the normal scan found no tag
# number) after the audit call has finished. 0 switches the second scan off.
BARCODE_SECOND_SCAN_WAIT_SEC = _float("BARCODE_SECOND_SCAN_WAIT_SEC", 1.0)
# Time cap for the retry ladder of one audit (only when the ladder is on).
BARCODE_LADDER_TIME_CAP_SEC = _float("BARCODE_LADDER_TIME_CAP_SEC", 10.0)

# --- Tag confirmation -----------------------------------------------------------------------
# A tag number that was read and not scanned passes only when one small Gemini call reads it again
# from the photos of that time alone. false = such a number passes without that call.
TAG_CONFIRM_ENABLED = _bool("TAG_CONFIRM_ENABLED", True)

# --- Tag re-read ----------------------------------------------------------------------------
TAG_REREAD_ENABLED = _bool("TAG_REREAD_ENABLED", False)

# --- Recapture (photo of a screen or printout) ----------------------------------------------
# Off by default: no recapture call is made. The caller cannot switch it on.
RECAPTURE_DETECTION_ENABLED = _bool("RECAPTURE_DETECTION_ENABLED", False)
# Used only when the check is on: true = a detection fails the audit, false = it is only logged.
RECAPTURE_ENFORCE = _bool("RECAPTURE_ENFORCE", False)
RECAPTURE_MIN_CONFIDENCE = _float("RECAPTURE_MIN_CONFIDENCE", 0.8)

# --- Condition ------------------------------------------------------------------------------
# "trimmed" (default) or "full".
CONDITION_DETAIL_LEVEL = _str("CONDITION_DETAIL_LEVEL", "trimmed").lower()
# New or worsened damage at or above this severity fails the condition check.
CONDITION_FAIL_SEVERITY = _str("CONDITION_FAIL_SEVERITY", "moderate").lower()

# --- Output text ----------------------------------------------------------------------------
# Only characters the consumer accepts are returned.
OUTPUT_ALLOWED_CHARACTERS_ENABLED = _bool("OUTPUT_ALLOWED_CHARACTERS_ENABLED", True)

# --- Prompts, logs, debug -------------------------------------------------------------------
PROMPT_HOT_RELOAD = _bool("PROMPT_HOT_RELOAD", False)
LOG_LEVEL = _str("LOG_LEVEL", "INFO").upper()
# One text debug file per audit in debug/ (local only, never committed).
AUDIT_DEBUG_FILE_ENABLED = _bool("AUDIT_DEBUG_FILE_ENABLED", False)
AUDIT_DEBUG_DIR = PROJECT_ROOT / "debug"


def condition_full() -> bool:
    return CONDITION_DETAIL_LEVEL == "full"
