"""Prompt helpers: untrusted-text wrapping and prompt file loading."""
from __future__ import annotations

import re
from pathlib import Path

_TAG = re.compile(r"</?\s*source\b[^>]*>", re.I)


def wrap_source(sid: str, text: str) -> str:
    """Wrap untrusted text; any source tags inside the content are removed so it cannot break out."""
    return f'<source id="{sid}">\n{_TAG.sub("", text)}\n</source>'


def load_prompt(prompts_dir: Path, name: str) -> str:
    return (prompts_dir / name).read_text()
