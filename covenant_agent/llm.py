"""Thin, deterministic-by-default client for the Kimi K3 endpoint on Modal.

Every LLM call in the pipeline goes through here so that decoding parameters,
retries, and the on-disk response cache are defined in exactly one place.

The cache is what makes reruns reproducible and cheap: a call is keyed by the
full request (model + parameters + messages), so re-running the pipeline after a
crash, or on the same data twice, replays the first response instead of paying
for it again and risking a different sample.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import time
from collections import Counter
from threading import Lock
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .config import LLM_CACHE_DIR
from .jsonio import parse_json
from openai import OpenAI

load_dotenv()

# Kimi K3 emits reasoning tokens before its answer, and they are charged against
# max_tokens. Every call therefore starts with a budget generous enough for the
# thinking plus the answer, and doubles it if the reply comes back truncated.
#
# Both limits below are hard. A document that provokes unusually long reasoning,
# or a model that loops, costs at most MAX_ATTEMPTS calls capped at
# MAX_TOKEN_CEILING tokens each -- it cannot quietly consume the run's time or
# budget. When the cap is reached the call raises, and callers degrade
# gracefully and record the failure rather than aborting the pipeline.
DEFAULT_MAX_TOKENS = 4096
MAX_TOKEN_CEILING = 32768
MAX_ATTEMPTS = 5


class LlmCallFailed(RuntimeError):
    """A call exhausted its retry budget. Carries enough context to trace it."""

    def __init__(self, label: str, attempts: int, budget: int, last_error: object) -> None:
        super().__init__(
            f"{label}: giving up after {attempts} attempts "
            f"(final max_tokens={budget}); last error: {last_error}"
        )
        self.label = label
        self.attempts = attempts
        self.budget = budget
        self.last_error = str(last_error)


class KimiClient:
    """OpenAI-compatible chat client with an on-disk response cache."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        temperature: float = 0.0,
        max_retries: int = MAX_ATTEMPTS,
    ) -> None:
        self.base_url = os.environ["MODAL_BASE_URL"]
        self.model = os.environ["KIMI_MODEL"]
        self.temperature = temperature
        self.max_retries = max_retries
        # Every exhausted call is recorded here so a run can report exactly what
        # it failed to read, instead of the failure showing up later as a
        # plausible-looking number.
        self.failures: list[dict[str, object]] = []
        self._lock = Lock()
        self._client = OpenAI(
            api_key=os.environ["MODAL_API_KEY"],
            base_url=self.base_url,
            timeout=600.0,
            max_retries=0,  # retries are handled here so they can be logged
        )
        # ``cache_dir=None`` means "the configured build directory"; pass
        # ``use_cache=False`` on a call to bypass the cache instead.
        self.cache_dir = Path(cache_dir) if cache_dir else LLM_CACHE_DIR
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- caching

    def _cache_path(self, payload: dict[str, Any]) -> Path | None:
        if not self.cache_dir:
            return None
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        return self.cache_dir / f"{hashlib.sha256(blob).hexdigest()}.json"

    # ------------------------------------------------------------------ calls

    def _record_failure(self, error: LlmCallFailed) -> None:
        with self._lock:
            self.failures.append(
                {
                    "label": error.label,
                    "attempts": error.attempts,
                    "final_max_tokens": error.budget,
                    "last_error": error.last_error,
                }
            )
        print(f"  [llm] FAILED {error}", file=sys.stderr, flush=True)

    def chat(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int = DEFAULT_MAX_TOKENS,
        use_cache: bool = True,
        label: str = "call",
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "top_p": 1.0,
            "max_tokens": max_tokens,
        }

        path = self._cache_path(payload) if use_cache else None
        if path and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["content"]

        last_error: Exception | None = None
        budget = max_tokens
        for attempt in range(self.max_retries):
            try:
                attempt_payload = {**payload, "max_tokens": budget}
                response = self._client.chat.completions.create(**attempt_payload)
                choice = response.choices[0]
                content = choice.message.content or ""

                # Kimi K3 is a reasoning model here: it spends tokens thinking
                # before it answers, and that thinking is charged against
                # max_tokens. A budget that only fits the answer therefore
                # returns finish_reason="length" with *empty* content -- no
                # error, just nothing. Since the amount of reasoning varies with
                # the document, the budget is doubled and retried rather than
                # guessed at up front.
                if not content.strip():
                    last_error = RuntimeError(
                        f"empty completion (finish_reason={choice.finish_reason}, "
                        f"max_tokens={budget})"
                    )
                    if budget >= MAX_TOKEN_CEILING:
                        break  # doubling further is pointless; fail now, loudly
                    budget = min(budget * 2, MAX_TOKEN_CEILING)
                    continue

                # An empty reply is never cached: doing so makes one truncated
                # response permanent for every later run.
                if path:
                    path.write_text(
                        json.dumps({"content": content}, ensure_ascii=False),
                        encoding="utf-8",
                    )
                return content
            except Exception as exc:  # noqa: BLE001 - surfaced after the retries
                last_error = exc
                time.sleep(min(2**attempt, 20))

        failure = LlmCallFailed(label, self.max_retries, budget, last_error)
        self._record_failure(failure)
        raise failure

    def complete(
        self, prompt: str, max_tokens: int = DEFAULT_MAX_TOKENS, use_cache: bool = False
    ) -> str:
        return self.chat([{"role": "user", "content": prompt}], max_tokens, use_cache)

    def vision(
        self,
        prompt: str,
        image_paths: list[Path],
        max_tokens: int = DEFAULT_MAX_TOKENS,
        use_cache: bool = True,
        label: str = "vision",
    ) -> str:
        """Read one or more rendered PDF pages. Used for image-only tables."""
        return self.chat(
            [{"role": "user", "content": _vision_parts(prompt, image_paths)}],
            max_tokens,
            use_cache,
            label=label,
        )

    def vision_consensus(
        self,
        prompt: str,
        image_paths: list[Path],
        max_tokens: int = DEFAULT_MAX_TOKENS,
        runs: int = 3,
        label: str = "vision-consensus",
    ) -> str:
        """Read a page ``runs`` times and return the answer the runs agree on.

        Text prompts on this endpoint are reproducible when the answer is short
        and typed, but image reads are not: measured over four identical
        requests, a table read differed once and a page-identity read came back
        *empty* three times out of four. Neither a retry nor a cache fixes that
        on its own -- a cache would just freeze whichever answer came first,
        including an empty one.

        Voting is on the parsed JSON rather than the raw bytes, so runs that
        differ only in key order or whitespace still agree, and empty or
        unparseable replies simply lose the vote instead of poisoning it.
        """
        payload = {"prompt": prompt, "images": [str(p) for p in image_paths],
                   "max_tokens": max_tokens, "runs": runs, "model": self.model}
        path = self._cache_path(payload)
        if path and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["content"]

        votes: dict[str, str] = {}
        tally: Counter[str] = Counter()
        for _ in range(runs):
            try:
                raw = self.chat(
                    [{"role": "user", "content": _vision_parts(prompt, image_paths)}],
                    max_tokens,
                    use_cache=False,
                    label=label,
                )
            except LlmCallFailed:
                continue  # this run simply does not get a vote
            if not raw.strip():
                continue
            try:
                key = json.dumps(parse_json(raw), sort_keys=True, ensure_ascii=False)
            except ValueError:
                continue
            tally[key] += 1
            votes.setdefault(key, raw)

        if not tally:
            return ""
        winner = votes[tally.most_common(1)[0][0]]
        if path:
            path.write_text(json.dumps({"content": winner}, ensure_ascii=False), encoding="utf-8")
        return winner


def _vision_parts(prompt: str, image_paths: list[Path]) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for image_path in image_paths:
        b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
        parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
    return parts
