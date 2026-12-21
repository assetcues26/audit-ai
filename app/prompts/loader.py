"""Load prompt text from app/prompts/md/.

Prompt files are plain text: no str.format is applied, so braces in a prompt are literal.
With PROMPT_HOT_RELOAD=true the files are read again on every call, so a prompt can be edited
without restarting the server.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.core import config

PROMPTS_DIR = Path(__file__).parent / "md"


@lru_cache(maxsize=None)
def _read(name: str) -> str:
    path = PROMPTS_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def load_prompt(name: str) -> str:
    if config.PROMPT_HOT_RELOAD:
        _read.cache_clear()
    return _read(name).strip()
