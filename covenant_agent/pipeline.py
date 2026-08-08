"""End-to-end run: documents in, ``submission.json`` out.

Each stage writes its output under ``build/`` so a run can be inspected, resumed
and audited: the page index, the document manifest, the extracted facts, the
ledger classification, and a per-cell reasoning trace recording which documents
and adjustments produced each answer.
"""

from __future__ import annotations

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

    for scenario_id in scenario_ids:
        scenario_facts = facts.get(scenario_id, {})
        state = apply_adjustments(scenario_id, scenario_facts, categories)
        values = quantities(state, scenario_facts)
        specs = scenario_facts.get("covenants", {})

        cells: dict[str, dict] = {}
        cell_trace: dict[str, dict] = {}
        for clause in template["answers"][scenario_id]:
            spec = specs.get(clause, {})
            actual, status, explanation = evaluate_covenant(spec, values)
            evidence, evidence_note = find_evidence(
                scenario_id, spec, scenario_facts, categories, state, status
            )
            cells[clause] = {
                "status": status,
                "actual": None if actual is None else round(actual, 2),
                "evidence_txn_id": evidence,
            }
            cell_trace[clause] = {
                "metric": spec.get("metric"),
                "direction": spec.get("direction"),
                "threshold": spec.get("threshold"),
                "quote": spec.get("quote"),
                "explanation": explanation,
                "evidence_reason": evidence_note,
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

    submission = {
        "team": SUBMISSION_TEAM,
        "contact_email": SUBMISSION_EMAIL,
        "model": client.model,
        "answers": answers,
    }
    write_json(output_path, submission)
    write_json(TRACE, trace)
    return submission
