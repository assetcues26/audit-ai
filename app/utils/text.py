"""Response text helpers: plain ASCII output and sentence formatting.

The consumer stores ASCII only, and accepts only a fixed set of characters in a response string.
"""

from __future__ import annotations

import re
import unicodedata

from app.core import config

_DB_SAFE_TEXT_MAP = {
    "'": "`",
    "‘": "`",
    "’": "`",
    "ʼ": "`",
    "´": "`",
    "′": "`",
    "\\": "/",
    "“": '"',
    "”": '"',
    "–": "-",
    "—": "-",
    "…": "...",
    " ": " ",
}
_DB_SAFE_TEXT_TABLE = str.maketrans(_DB_SAFE_TEXT_MAP)

_ASCII_SYMBOL_MAP = {
    "°": " deg", "²": "2", "³": "3", "¹": "1", "½": "1/2",
    "¼": "1/4", "¾": "3/4", "×": "x", "÷": "/", "±": "+/-",
    "µ": "u", "μ": "u", "Ω": "ohm", "α": "a", "β": "b",
    "Ø": "O", "ø": "o", "₹": "Rs ", "€": "EUR ", "£": "GBP ",
    "¥": "JPY ", "®": "", "™": "", "©": "", "•": "-",
    "·": ".", "″": '"',
}
_ASCII_SYMBOL_TABLE = str.maketrans(_ASCII_SYMBOL_MAP)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DISALLOWED_OUTPUT_CHARS_RE = re.compile(r"[^a-zA-Z0-9!#$()*+,\-\.=\?@\[\]\^_{ }~/&|:<>]")
_ALLOWED_CHAR_REPLACEMENTS = {
    "`": "", "'": "", '"': "",
    ";": ",",
    "%": " percent",
    "\n": " ", "\r": " ", "\t": " ",
}
_SPACE_RUN_RE = re.compile(r" {2,}")


def to_safe_text(value: str) -> str:
    """Fold a response string to the plain ASCII the consumer accepts. Never raises."""
    text = value.translate(_DB_SAFE_TEXT_TABLE)
    if not text.isascii():
        text = text.translate(_ASCII_SYMBOL_TABLE)
        if not text.isascii():
            text = "".join(ch for ch in unicodedata.normalize("NFKD", text) if ch.isascii())
    text = _CONTROL_CHARS_RE.sub(" ", text)
    if config.OUTPUT_ALLOWED_CHARACTERS_ENABLED and _DISALLOWED_OUTPUT_CHARS_RE.search(text):
        text = _DISALLOWED_OUTPUT_CHARS_RE.sub(
            lambda m: _ALLOWED_CHAR_REPLACEMENTS.get(m.group(0), ""), text
        )
        text = _SPACE_RUN_RE.sub(" ", text)
    return text


def sanitize_output(value):
    """Apply to_safe_text to every string in a response payload (keys are left alone)."""
    if isinstance(value, str):
        return to_safe_text(value)
    if isinstance(value, dict):
        return {key: sanitize_output(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_output(item) for item in value]
    return value


def as_sentence(text: str | None) -> str | None:
    """Start with a capital letter and end with a full stop."""
    if not text:
        return text
    text = " ".join(str(text).split())
    if not text:
        return text
    if text[0].isalpha() and text[0].islower():
        text = text[0].upper() + text[1:]
    if text[-1].isalnum() or text[-1] in ")]":
        text += "."
    return text


def clean_str(value, max_len: int = 200) -> str | None:
    """A model-written string, trimmed; None for empty or placeholder values."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text or text.lower() in ("none", "null", "n/a", "na", "nil", "unknown"):
        return None
    return text[:max_len]


def join_sentences(sentences) -> str | None:
    """Join reasons into one message, dropping empty and repeated sentences."""
    seen: list[str] = []
    for sentence in sentences:
        sentence = as_sentence(sentence)
        if sentence and sentence not in seen:
            seen.append(sentence)
    return " ".join(seen) if seen else None
