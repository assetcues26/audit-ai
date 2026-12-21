"""Terminal logging: every line carries the audit id, and each step logs its time."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar

_audit_id: ContextVar[str] = ContextVar("audit_log_id", default="-")

logger = logging.getLogger("audit")


class _AuditIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.audit_id = _audit_id.get()
        return True


def setup_logging(level: str = "INFO") -> None:
    """Configure the root logger once. Safe to call more than once."""
    root = logging.getLogger()
    if getattr(root, "_audit_configured", False):
        return
    handler = logging.StreamHandler()
    handler.addFilter(_AuditIdFilter())
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(audit_id)s] %(message)s")
    )
    root.addHandler(handler)
    root.setLevel(getattr(logging, level, logging.INFO))
    # The Gemini SDK and HTTP client are chatty at INFO; keep them to warnings.
    for noisy in ("httpx", "httpcore", "google_genai", "google.genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._audit_configured = True  # type: ignore[attr-defined]


def set_audit_log_id(audit_id: str) -> None:
    _audit_id.set(audit_id)


@contextmanager
def step(name: str, timings: dict):
    """Time one step, store it in `timings` (ms) and log it."""
    started = time.perf_counter()
    try:
        yield
    finally:
        ms = int((time.perf_counter() - started) * 1000)
        timings[name] = ms
        logger.info(f"step {name}: {ms} ms")
