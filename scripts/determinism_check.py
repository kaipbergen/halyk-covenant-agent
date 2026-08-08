#!/usr/bin/env python3
"""Empirically test whether the Modal-hosted Kimi K3 endpoint is deterministic.

Reproducibility of the whole pipeline rests on this: the organizers re-run the
repo with their own key and expect the same submission.json. Moonshot's
first-party API pins temperature=1.0, but Modal serves K3 through vLLM, which
normally honours temperature=0 -- so we measure rather than assume.

The measurement is run in two modes, because they give different answers:

  free-form  a prompt that invites a paragraph of prose
  strict     the same content extracted as JSON only, no prose

Empirically (see README) free-form drifts while strict JSON is byte-identical,
which is why every pipeline prompt is written in the strict style.

Usage: python scripts/determinism_check.py [runs]
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from covenant_agent.llm import KimiClient  # noqa: E402

CLAUSE_TEXT = """Пункт 6.2. Заёмщик обязуется, чтобы совокупные выплаты в пользу связанных
сторон за отчётный период не превышали 4,250,000 долларов США. Пункт 6.3. Коэффициент
покрытия процентов (EBITDA / Процентные расходы) должен составлять не менее 3.25."""

FREEFORM_PROMPT = f"""{CLAUSE_TEXT}

Опиши одним подробным абзацем, как ты понимаешь эти два пункта договора."""

STRICT_PROMPT = f"""Прочитай фрагмент договора и верни ТОЛЬКО JSON, без пояснений и без markdown.

{CLAUSE_TEXT}

Формат: {{"covenants":[{{"clause":"6.2","direction":"max","threshold":4250000,"unit":"usd","metric":"<метрика словами документа>"}}]}}"""


def _normalise_json(text: str) -> str:
    stripped = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        return json.dumps(json.loads(stripped), sort_keys=True, ensure_ascii=False)
    except json.JSONDecodeError as exc:
        return f"<unparseable: {exc}>"


def run_mode(client: KimiClient, name: str, prompt: str, runs: int) -> bool:
    print(f"\n--- {name} ---")
    outputs = [client.complete(prompt, max_tokens=800) for _ in range(runs)]
    for i, text in enumerate(outputs, 1):
        print(f"  run {i}: {len(text):>5} chars  sha256[:12]={hashlib.sha256(text.encode()).hexdigest()[:12]}")

    raw_identical = all(o == outputs[0] for o in outputs)
    print(f"  byte-identical: {raw_identical}")
    if name == "strict":
        parsed = [_normalise_json(o) for o in outputs]
        print(f"  semantically identical after JSON parse: {all(p == parsed[0] for p in parsed)}")
    return raw_identical


def main() -> int:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    # complete() bypasses the response cache, so each run is a real sample; a
    # cached reply would make every run trivially "identical".
    client = KimiClient()
    print(f"model={client.model}\nbase_url={client.base_url}\nruns={runs}, temperature=0, top_p=1")

    free_ok = run_mode(client, "free-form", FREEFORM_PROMPT, runs)
    strict_ok = run_mode(client, "strict", STRICT_PROMPT, runs)

    print("\nVERDICT:")
    print(f"  free-form prose : {'deterministic' if free_ok else 'NOT deterministic'}")
    print(f"  strict JSON     : {'deterministic' if strict_ok else 'NOT deterministic'}")
    return 0 if strict_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
