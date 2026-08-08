"""Parsing helpers for LLM output.

Every prompt in this pipeline asks for JSON and nothing else, because that is
the regime in which the Modal endpoint is byte-for-byte reproducible (see
``scripts/determinism_check.py``). Models still occasionally wrap the object in
a markdown fence or add a stray sentence, so parsing is tolerant of those two
failure modes and strict about everything else.
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json(text: str) -> Any:
    """Extract the first JSON value from a model response."""
    cleaned = _FENCE.sub("", text.strip()).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # Fall back to the outermost brace/bracket span, which handles a model that
    # prefixed the object with a sentence of commentary.
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"could not parse JSON from model output: {text[:400]!r}")


def read_json(path) -> Any:
    from pathlib import Path

    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value: Any) -> None:
    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
