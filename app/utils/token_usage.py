"""Per-audit record of Gemini calls: tokens, time, attempts, errors.

The collector lives in a contextvar: FastAPI runs many requests on one thread, and every asyncio
task and worker thread started for an audit sees that audit's collector, so audits never mix up
their counts.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import asdict, dataclass, field


@dataclass
class CallRecord:
    label: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cached_tokens: int = 0
    ms: int = 0
    attempts: int = 0
    images: int = 0
    error: str | None = None


@dataclass
class AuditUsage:
    calls: list[CallRecord] = field(default_factory=list)

    def add(self, record: CallRecord) -> None:
        self.calls.append(record)

    def totals(self) -> dict:
        return {
            "llm_calls": len(self.calls),
            "input_tokens": sum(c.input_tokens for c in self.calls),
            "output_tokens": sum(c.output_tokens for c in self.calls),
            "thinking_tokens": sum(c.thinking_tokens for c in self.calls),
            "cached_tokens": sum(c.cached_tokens for c in self.calls),
        }

    def as_list(self) -> list[dict]:
        return [asdict(c) for c in self.calls]


_current: ContextVar[AuditUsage | None] = ContextVar("audit_usage", default=None)


def start_audit_usage() -> AuditUsage:
    usage = AuditUsage()
    _current.set(usage)
    return usage


def get_audit_usage() -> AuditUsage | None:
    return _current.get()


def record_call(record: CallRecord) -> None:
    usage = _current.get()
    if usage is not None:
        usage.add(record)


def extract_gemini_usage(response) -> dict:
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return {}

    def _n(name: str) -> int:
        try:
            return int(getattr(meta, name, 0) or 0)
        except (TypeError, ValueError):
            return 0

    return {
        "input_tokens": _n("prompt_token_count"),
        "output_tokens": _n("candidates_token_count"),
        "thinking_tokens": _n("thoughts_token_count"),
        "cached_tokens": _n("cached_content_token_count"),
    }
