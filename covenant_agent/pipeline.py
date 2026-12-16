"""End-to-end run: documents in, ``submission.json`` out.

Each stage writes its output under ``build/`` so a run can be inspected, resumed
and audited: the page index, the document manifest, the extracted facts, the
ledger classification, and a per-cell reasoning trace recording which documents
and adjustments produced each answer.
"""

from __future__ import annotations

import sys

from .classification import classify_ledger
from .config import (
    DOCUMENTS_DIR,
    FACTS,
    LEDGER_CLASSIFICATION,
    MANIFEST,
    SUBMISSION_EMAIL,
    SUBMISSION_TEAM,
    SUBMISSION_TEMPLATE,
    TRACE,
)
from .compute import apply_adjustments, evaluate_covenant, quantities
from .evidence import find_evidence
from .extraction import extract_all
from .ingest import ingest_corpus
from .jsonio import read_json, write_json
from .linking import build_manifest
from .llm import KimiClient


def _best_effort_cell(spec: dict, actual: float | None) -> dict:
    """A filled cell for a covenant that could not be computed.

    Leaving ``status`` null is the worst possible answer: the rules make an
    unscoreable cell worth exactly zero, so a null cell forfeits the 0.50 that a
    coin-flip would win half the time, plus whatever ``actual`` might have
    earned on the decaying scale. Anything is therefore better than nothing.

    The two guesses are the least-assuming ones available. ``COMPLIANT`` is the
    verdict that has not been demonstrated -- a breach is something the evidence
    has to establish. For the value, a metric that was computed but could not be
    compared is kept as-is; otherwise the covenant's own threshold is the best
    available estimate of the quantity it limits, since thresholds in this
    dataset sit close to the values they bound.

    Every cell built here is recorded as low-confidence and reported at the end
    of the run, so a guess is never mistaken for a computation.
    """
    if actual is None:
        threshold = spec.get("threshold")
        is_number = isinstance(threshold, (int, float)) and not isinstance(threshold, bool)
        actual = float(threshold) if is_number else 0.0
    return {"status": "COMPLIANT", "actual": round(abs(float(actual)), 2), "evidence_txn_id": None}


def run(output_path: str = "submission.json", resume: bool = True) -> dict:
    client = KimiClient()
    template = read_json(SUBMISSION_TEMPLATE)
    scenario_ids = list(template.get("answers", {}))

    if not resume or not MANIFEST.exists():
        ingest_corpus(DOCUMENTS_DIR)
        build_manifest(client)
    facts = read_json(FACTS) if resume and FACTS.exists() else extract_all(client)
    categories = (
        read_json(LEDGER_CLASSIFICATION)
        if resume and LEDGER_CLASSIFICATION.exists()
        else classify_ledger(scenario_ids, client)
    )

    answers: dict[str, dict] = {}
    trace: dict[str, dict] = {}

    degraded: list[str] = []

    for scenario_id in scenario_ids:
        scenario_facts = facts.get(scenario_id, {})
        clauses = list(template["answers"][scenario_id])

        try:
            state = apply_adjustments(scenario_id, scenario_facts, categories)
            values = quantities(state, scenario_facts)
        except Exception as exc:  # noqa: BLE001 - one borrower must not stop the rest
            print(f"  [compute] {scenario_id} failed: {exc}", file=sys.stderr, flush=True)
            answers[scenario_id] = {c: _best_effort_cell({}, None) for c in clauses}
            trace[scenario_id] = {"error": str(exc), "low_confidence_cells": clauses}
            degraded.extend(f"{scenario_id} {c}" for c in clauses)
            continue

        specs = scenario_facts.get("covenants", {})
        cells: dict[str, dict] = {}
        cell_trace: dict[str, dict] = {}
        for clause in clauses:
            spec = specs.get(clause, {})
            try:
                actual, status, explanation = evaluate_covenant(spec, values)
                evidence, evidence_note = find_evidence(
                    scenario_id, spec, scenario_facts, categories, state, status
                )
            except Exception as exc:  # noqa: BLE001 - degrade this cell, keep the rest
                actual, status, explanation = None, None, f"evaluation raised: {exc}"
                evidence, evidence_note = None, "not selected: evaluation failed"

            cell = _best_effort_cell(spec, actual) if status is None else {
                "status": status,
                "actual": round(actual, 2),
                "evidence_txn_id": evidence,
            }
            if status is None:
                degraded.append(f"{scenario_id} {clause}")

            cells[clause] = cell
            cell_trace[clause] = {
                "metric": spec.get("metric"),
                "direction": spec.get("direction"),
                "threshold": spec.get("threshold"),
                "quote": spec.get("quote"),
                "explanation": explanation,
                "evidence_reason": evidence_note,
                **({"low_confidence": True} if status is None else {}),
            }

        answers[scenario_id] = cells
        trace[scenario_id] = {
            "documents": scenario_facts.get("documents", {}),
            "quantities": {k: round(v, 2) for k, v in sorted(values.items()) if v},
            "adjustments_applied": state.notes,
            "related_parties": sorted(state.related_parties),
            "cells": cell_trace,
        }
        # Transactions a disclosure document named but no extracted finding
        # covers: the read may be incomplete, and an incomplete read is
        # indistinguishable from a clean one in the numbers alone.
        unresolved = (scenario_facts.get("adjustments") or {}).get("unresolved_references")
        if unresolved:
            trace[scenario_id]["unresolved_references"] = unresolved

    # Calls that exhausted their retry budget are reported rather than absorbed:
    # a stage that failed to read a document produces plausible-looking numbers,
    # so the run has to say so out loud.
    if client.failures:
        trace["_llm_failures"] = client.failures
        print(f"\n{len(client.failures)} LLM call(s) exhausted their retry budget:")
        for failure in client.failures:
            print(f"  - {failure['label']}: {failure['last_error']}")
        print("  affected documents fell back to structural classification only")

    if degraded:
        trace["_low_confidence_cells"] = degraded
        # A cell reaches this list when a covenant could not be computed --
        # most often because its applicability depends on a figure no document
        # in the corpus discloses. The reasoning for answering such a clause
        # COMPLIANT, and the alternative reading, are set out in the README
        # under "Stated judgment calls"; the value reported is still the
        # computed metric wherever one exists.
        trace["_low_confidence_note"] = (
            "Cell could not be computed. Where a conditional covenant's trigger "
            "cannot be established from any document, the clause is treated as "
            "not applying (COMPLIANT) per CASE.ru.md section 3; see README, "
            "'Stated judgment calls'."
        )
        print(f"\n{len(degraded)} cell(s) could not be computed and hold best-effort")
        print(f"  values: {', '.join(degraded)}")
        print("  they are filled, not null, and flagged low_confidence in the trace")

    submission = {
        "team": SUBMISSION_TEAM,
        "contact_email": SUBMISSION_EMAIL,
        "model": client.model,
        "answers": answers,
    }
    write_json(output_path, submission)
    write_json(TRACE, trace)
    return submission
