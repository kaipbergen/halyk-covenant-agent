# Devlog

## 2026-12-06

The project had zero automated tests despite the arithmetic/decision core
(`formula.py`, `ledger.py`, `compute.py`, `evidence.py`) being exactly the kind
of pure, model-free logic that's cheap to pin down and expensive to get wrong
silently — which is also the project's own stated failure mode ("no exception,
just a wrong number"). Added a pytest suite (59 tests, no network/API/model
calls needed) covering that core, plus a GitHub Actions workflow to run it on
every push/PR.

Writing the tests surfaced two real, previously-undetected bugs, both fixed
with a regression test alongside:

1. `formula.evaluate()` validated that a numeric *literal* in an expression
   wasn't a bool, but skipped the same check for a Name node resolved from the
   caller's quantities dict — a bool silently coerced to 1.0/0.0, and any other
   non-numeric value raised a bare `ValueError` instead of the module's own
   `FormulaError`, breaking the error-type contract `compute.py` relies on.
2. `evidence.py`'s `_document_touched()` scans every adjustment note for a
   transaction id to decide which rows evidence_txn_id may point at — but a
   *declined* reclassification's own note names its subject too ("not applied -
   reclassification to X was considered and declined"), so a row nothing was
   actually done to could still get swept up and reported as decisive instead
   of the null/aggregate answer it should produce. Same shape as the
   documented "applying a declined finding" trap, just in the evidence step.

Both fixes are narrow (a few lines each) and were not re-validated against a
full pipeline run on the public set — that needs a Modal API key this session
didn't have — so re-run `scripts/score_submission.py` against the public
ground truth before relying on them for the private-set submission on 9 Aug.

Ideas for next time:
- Extend the test suite to `linking.py`'s account-code regex (the
  letter-spaced-header case, `"A C C - 7 8 0 4"`) and `classification.py`'s
  category assignment — both are pure-ish and currently untested.
- `scripts/score_submission.py` itself has no tests; a handful of fixed
  pred/key pairs with known expected per-cell scores would catch a regression
  in the scoring formula itself, which would otherwise look like a pipeline
  regression and send me chasing the wrong file.
- `submission.json` currently checked into the repo has scenario ids (S1, S2,
  F1, KC, X1...) that don't match `agentic-bank-public/ground_truth.json`'s
  (P1-P10, B1, B4) — it's a stale artifact from a different (evaluation-set)
  run. Worth either regenerating it against the public set or removing it from
  version control so a stale file isn't mistaken for the real public-set
  result.
