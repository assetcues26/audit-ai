"""One text debug file per audit, in debug/<date>/<AuditId>_<time>.json.

Local only: the debug/ folder is in .gitignore and never committed. It holds what stays out of
the response and the terminal (prompts, raw Gemini replies, routing, decisions). It never holds
photos or base64. Writing it can never break an audit: every failure is logged and ignored.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path

from app.core import config

logger = logging.getLogger("audit")

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def debug_path(audit_id: str, when: datetime) -> Path:
    name = _SAFE_NAME_RE.sub("_", str(audit_id or "audit"))[:60] or "audit"
    return config.AUDIT_DEBUG_DIR / when.strftime("%Y-%m-%d") / f"{name}_{when.strftime('%H%M%S')}.json"


def _strip_binary(value):
    """Defence in depth: never write bytes into the file, whatever a record holds."""
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes omitted>"
    if isinstance(value, dict):
        return {k: _strip_binary(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strip_binary(v) for v in value]
    return value


def write_debug_file(record: dict, path: Path) -> Path | None:
    """Write the record as pretty JSON. Returns the path, or None if it could not be written."""
    if not config.AUDIT_DEBUG_FILE_ENABLED:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(_strip_binary(record), indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        logger.info(f"debug file: {path}")
        return path
    except Exception as e:  # never let the debug file break an audit
        logger.warning(f"debug file could not be written: {e}")
        return None
