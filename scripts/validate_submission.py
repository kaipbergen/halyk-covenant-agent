#!/usr/bin/env python3
"""
Validate submission.json's shape before it is submitted.

CASE.ru.md's own assembly step (see CLAUDE.md step 7) calls for exactly this:
output must match submission_template.json's keys -- nothing added, renamed,
or removed -- and every cell must be parseable JSON with correct types. The
contest's scoring rule makes the cost of getting this wrong severe: an
invalid status or a cell under the wrong key scores the *whole cell* zero,
with no partial credit, so a shape bug is worse than almost any logic bug.

This checks structure only -- it has no opinion on whether a value is
*correct*, only on whether the submission is shaped the way the grader
expects (plus one step beyond shape: that a non-null evidence_txn_id names a
transaction that actually exists in that scenario's ledger rows, which a
format- and prefix-only check cannot catch -- see the known_txn_ids
docstring below). Score with score_submission.py (against a known key)
separately.

Usage:
    python scripts/validate_submission.py submission.json
    python scripts/validate_submission.py submission.json path/to/submission_template.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TXN_ID_RE = re.compile(r"^TXN-[A-Za-z0-9]+-\d+$")
VALID_STATUSES = {"COMPLIANT", "BREACH"}
TOP_LEVEL_STRING_FIELDS = ("team", "contact_email", "model")


def validate_submission(
    submission: dict, template: dict, known_txn_ids: set[str] | None = None
) -> list[str]:
    """Return a list of problems; empty means the submission is well-formed.

    *known_txn_ids*, if given, is every ``txn_id`` the ledger actually
    contains. A malformed or wrong-scenario evidence_txn_id is caught without
    it, but a well-formed id for the right scenario that simply does not
    exist -- a transposed digit, an off-by-one in the sequence, a plausible
    id the model invented rather than copied -- looks fine to those checks
    and would otherwise reach the grader unnoticed. Passing it on is what
    makes that class of mistake visible here instead.
    """
    problems: list[str] = []

    if not isinstance(submission, dict):
        return ["submission is not a JSON object"]

    for field in TOP_LEVEL_STRING_FIELDS:
        if not isinstance(submission.get(field), str):
            problems.append(f"top-level '{field}' is missing or not a string")

    # template's own top-level keys (team/contact_email/model/answers) are the
    # whole contract; anything beyond them was added, not asked for.
    extra_top = set(submission) - (set(template) | set(TOP_LEVEL_STRING_FIELDS) | {"answers"})
    for key in sorted(extra_top):
        problems.append(f"unexpected top-level key '{key}'")

    answers = submission.get("answers")
    expected_scenarios = template.get("answers", {})
    if not isinstance(answers, dict):
        problems.append("'answers' is missing or not an object")
        return problems

    missing_scenarios = set(expected_scenarios) - set(answers)
    extra_scenarios = set(answers) - set(expected_scenarios)
    for sid in sorted(missing_scenarios):
        problems.append(f"missing scenario '{sid}'")
    for sid in sorted(extra_scenarios):
        problems.append(f"unexpected scenario '{sid}' (not in template)")

    for sid, expected_cells in expected_scenarios.items():
        if sid not in answers:
            continue
        scenario = answers[sid]
        if not isinstance(scenario, dict):
            problems.append(f"{sid}: scenario value is not an object")
            continue

        missing_cells = set(expected_cells) - set(scenario)
        extra_cells = set(scenario) - set(expected_cells)
        for cid in sorted(missing_cells):
            problems.append(f"{sid}.{cid}: missing covenant")
        for cid in sorted(extra_cells):
            problems.append(f"{sid}.{cid}: unexpected covenant (not in template)")

        for cid in expected_cells:
            if cid in scenario:
                problems.extend(_validate_cell(sid, cid, scenario[cid], known_txn_ids))

    return problems


def _validate_cell(
    scenario_id: str, covenant_id: str, cell: object, known_txn_ids: set[str] | None = None
) -> list[str]:
    label = f"{scenario_id}.{covenant_id}"
    problems: list[str] = []

    if not isinstance(cell, dict):
        return [f"{label}: cell is not an object"]

    expected_keys = {"status", "actual", "evidence_txn_id"}
    extra_keys = set(cell) - expected_keys
    missing_keys = expected_keys - set(cell)
    for key in sorted(extra_keys):
        problems.append(f"{label}: unexpected key '{key}'")
    for key in sorted(missing_keys):
        problems.append(f"{label}: missing key '{key}'")

    status = cell.get("status")
    if status not in VALID_STATUSES:
        problems.append(f"{label}: status {status!r} is not 'COMPLIANT' or 'BREACH'")

    actual = cell.get("actual")
    if actual is not None:
        if not isinstance(actual, (int, float)) or isinstance(actual, bool):
            problems.append(f"{label}: actual {actual!r} is not numeric")
        elif actual < 0:
            problems.append(f"{label}: actual {actual!r} is negative; report a positive magnitude")

    evidence = cell.get("evidence_txn_id")
    if evidence is not None:
        if not isinstance(evidence, str) or not TXN_ID_RE.match(evidence):
            problems.append(f"{label}: evidence_txn_id {evidence!r} is not a TXN-<scenario>-#### id")
        elif f"TXN-{scenario_id}-" not in evidence:
            problems.append(
                f"{label}: evidence_txn_id {evidence!r} does not belong to scenario {scenario_id}"
            )
        elif known_txn_ids is not None and evidence not in known_txn_ids:
            problems.append(
                f"{label}: evidence_txn_id {evidence!r} does not exist in the ledger"
            )

    return problems


def main() -> None:
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        sys.exit(1)

    submission_path = sys.argv[1]
    template_path = (
        sys.argv[2] if len(sys.argv) == 3 else "agentic-bank-public/submission_template.json"
    )

    submission = json.load(open(submission_path, encoding="utf-8"))
    template = json.load(open(template_path, encoding="utf-8"))

    known_txn_ids: set[str] | None
    try:
        from covenant_agent.ledger import load_ledger

        known_txn_ids = {txn.txn_id for txn in load_ledger()}
    except (ImportError, FileNotFoundError, OSError) as exc:
        print(f"note: ledger unavailable, skipping evidence_txn_id existence check ({exc})")
        known_txn_ids = None

    problems = validate_submission(submission, template, known_txn_ids)
    if not problems:
        print(f"OK: {submission_path} matches {template_path}'s shape exactly.")
        return

    print(f"{len(problems)} problem(s) found in {submission_path}:")
    for problem in problems:
        print(f"  - {problem}")
    sys.exit(1)


if __name__ == "__main__":
    main()
