"""Reading pages whose content is a raster image rather than text.

Several load-bearing tables in this corpus -- EBITDA add-back schedules, KYC
ownership tables, subsidiary security-coverage schedules -- are embedded as
images, and one whole document has no text layer at all. Text extraction returns
successfully and empty for those, so they have to be read from a rendering.

Both readers here return *short, typed* JSON. That is a determinism requirement,
not a style preference: on this endpoint, long free-form generation drifts
between identical requests while short constrained output is byte-identical
(measured by ``scripts/determinism_check.py``). An earlier version of this module
asked for a full page transcript and was reproducible only 3 runs in 4.
"""

from __future__ import annotations

from pathlib import Path

from .jsonio import parse_json
from .llm import KimiClient, LlmCallFailed

IDENTITY_PROMPT = """Посмотри на страницу документа. Верни ТОЛЬКО JSON, без пояснений.

{"organisation":"<название организации, дословно, или null>",
 "account_id":"<идентификатор счёта ровно как напечатан, или null>",
 "doc_title":"<заголовок документа, дословно, не более 12 слов, или null>"}"""

TABLE_PROMPT = """Посмотри на страницу документа. Верни ТОЛЬКО JSON, без пояснений.

Перепиши таблицу и правило под ней:

{"heading":"<заголовок над таблицей или null>",
 "columns":["<заголовок столбца>", ...],
 "rows":[["<ячейка>", "<ячейка>", ...], ...],
 "rule_text":"<предложение под таблицей, устанавливающее порог, дословно, или null>",
 "threshold_value":<число без разделителей и знака валюты, или null>,
 "threshold_unit":"usd"|"percent"|null}

Числа в ячейках переписывай ровно как напечатано, вместе со знаками после запятой.
Не добавляй строки, которых нет в таблице."""


def read_identity(client: KimiClient, image: Path) -> dict:
    """Who and what a page is -- used to identify documents with no text layer."""
    try:
        payload = parse_json(client.vision_consensus(IDENTITY_PROMPT, [image], max_tokens=3000))
    except (LlmCallFailed, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def read_table(client: KimiClient, image: Path) -> dict:
    """A table and the threshold rule printed beneath it."""
    try:
        payload = parse_json(client.vision_consensus(TABLE_PROMPT, [image], max_tokens=4000))
    except (LlmCallFailed, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    payload.setdefault("rows", [])
    payload.setdefault("columns", [])
    return payload


def render_table(payload: dict) -> str:
    """Flatten a table read back into text, for prompts that consume documents."""
    if not payload:
        return ""
    lines: list[str] = []
    if payload.get("heading"):
        lines.append(str(payload["heading"]))
    if payload.get("columns"):
        lines.append(" | ".join(str(c) for c in payload["columns"]))
    for row in payload.get("rows", []):
        cells = row if isinstance(row, list) else [row]
        lines.append(" | ".join("" if c is None else str(c) for c in cells))
    if payload.get("rule_text"):
        lines.append(str(payload["rule_text"]))
    return "\n".join(lines)
