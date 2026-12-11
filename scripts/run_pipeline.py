#!/usr/bin/env python3
"""Run the covenant agent end to end and write ``submission.json``.

    python scripts/run_pipeline.py                         # public dataset
    python scripts/run_pipeline.py --data path/to/dataset  # private dataset
    python scripts/run_pipeline.py --fresh                 # ignore cached work

Reads MODAL_API_KEY, MODAL_BASE_URL and KIMI_MODEL from the environment or a
local .env file (see env.example).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", help="dataset folder (default: agentic-bank-public)")
    parser.add_argument("--build", help="working directory for intermediates (default: build)")
    parser.add_argument("--out", default="submission.json", help="output path")
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="recompute every stage instead of reusing what is already in the build directory",
    )
    args = parser.parse_args()

    # Set before importing the package: config reads these at import time.
    if args.data:
        os.environ["COVENANT_DATA_DIR"] = str(Path(args.data).resolve())
    if args.build:
        os.environ["COVENANT_BUILD_DIR"] = str(Path(args.build).resolve())

    from covenant_agent.config import BUILD_DIR, DATA_DIR, GROUND_TRUTH, SUBMISSION_TEMPLATE
    from covenant_agent.jsonio import read_json
    from covenant_agent.ledger import load_ledger
    from covenant_agent.pipeline import run
    from scripts.validate_submission import validate_submission

    print(f"dataset : {DATA_DIR}")
    print(f"build   : {BUILD_DIR}")
    submission = run(output_path=args.out, resume=not args.fresh)

    cells = sum(len(v) for v in submission["answers"].values())
    unanswered = [
        f"{sid} {clause}"
        for sid, clauses in submission["answers"].items()
        for clause, cell in clauses.items()
        if cell["status"] not in ("COMPLIANT", "BREACH") or cell["actual"] is None
    ]
    print(f"\nwrote {args.out}: {len(submission['answers'])} scenarios, {cells} cells")
    for field in ("team", "contact_email"):
        if not str(submission.get(field) or "").strip():
            print(
                f"WARNING: top-level '{field}' is empty - the rules require it filled. "
                f"Set SUBMISSION_{field.replace('contact_', '').upper()} in .env"
            )
    if unanswered:
        print(f"INCOMPLETE CELLS ({len(unanswered)}): {', '.join(unanswered)}")
    else:
        print("every cell has a status and a numeric actual")

    known_txn_ids = {txn.txn_id for txn in load_ledger()}
    shape_problems = validate_submission(submission, read_json(SUBMISSION_TEMPLATE), known_txn_ids)
    if shape_problems:
        print(f"\nSHAPE PROBLEMS ({len(shape_problems)}) -- submission.json does not match "
              f"submission_template.json's keys exactly:")
        for problem in shape_problems:
            print(f"  - {problem}")
    else:
        print("shape matches submission_template.json exactly")

    if GROUND_TRUTH.exists():
        print(f"\nscore against {GROUND_TRUTH.name}:")
        subprocess.run(
            [sys.executable, str(Path(__file__).with_name("score_submission.py")),
             args.out, str(GROUND_TRUTH)],
            check=False,
        )
    return 1 if (unanswered or shape_problems) else 0


if __name__ == "__main__":
    raise SystemExit(main())
