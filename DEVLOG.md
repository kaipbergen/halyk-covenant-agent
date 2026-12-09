# Devlog

## 2026-12-09

Worked through the three "ideas for next time" left by 2026-12-06, in order:

1. Added `tests/test_linking.py` for `accounts_in_text()` and
   `_normalise_name()` — the letter-spaced-header match, the
   shorter-id-shadowed-by-longer-id rule, and the near-duplicate-name
   non-collision guarantee the join-by-`account_id` design depends on.
2. Added `tests/test_score_submission.py` for `score_cell()`: fixed pred/key
   pairs pinning the status/actual/evidence point values, the 0.05
   relative-error decay curve, the zero-key absolute-error edge case, the
   bool-is-not-numeric guard, and the null-key-evidence-rides-actual rule in
   both directions.
3. Confirmed the stale `submission.json` flagged last time really is an
   evaluation-set artifact (scenario ids `S1`/`F1`/`KC`/... vs the public
   set's `P1`-`P10`/`B1`/`B4`) and removed it from version control rather than
   regenerating it — this session has no `MODAL_API_KEY`, so a regenerated
   copy wasn't an option, and a stale copy sitting in the repo risked being
   mistaken for a real public-set run. `submission.json` is now a gitignored,
   `scripts/run_pipeline.py`-generated artifact, same as `submission_hidden.json`.

Also added `scripts/validate_submission.py`, which wasn't on the prior list
but fills a real gap: CLAUDE.md's own assembly step calls for validating
output "nothing added/renamed/removed" and "parseable JSON with correct
types" before submitting, and no code did this. It diffs a submission's keys
against `submission_template.json`'s exactly (scenarios, covenant ids, each
cell's own three keys) and checks per-field types — this is what first
confirmed, mechanically, that the old `submission.json` belonged to a
different scenario set entirely. Wired into `run_pipeline.py`'s end-of-run
report, and it now contributes to the run's exit code.

None of this touched the model-calling stages (`extraction.py`,
`classification.py`, `vision.py`, `llm.py`) or re-ran the pipeline against the
public set — still no API key available this session. Test suite is 104
cases, still zero network/API/model calls.

Ideas for next time:
- `classification.py`'s pure, non-LLM surface (`_category_menu`,
  `_render`) is thin enough that it may not be worth a dedicated test file —
  but the regex/structural rules in `linking.py`'s `_classify_one` (the
  `COVENANT_ARTICLE_RE` / `SUPERSEDED_MARKERS` override logic that outranks
  the model's own verdict) are exactly the kind of pure logic the last two
  sessions have been targeting, and are still untested.
- Get a `MODAL_API_KEY` into this environment well before 9 Aug and do one
  full `scripts/run_pipeline.py` + `scripts/score_submission.py` pass against
  the public set — the last two sessions' fixes (formula bool-coercion,
  declined-reclassification evidence, now nothing logic-affecting) have not
  been checked against a live run since 2026-12-06's changes landed.
- `scripts/validate_submission.py` checks shape but not cross-cell
  consistency (e.g. an `evidence_txn_id` that doesn't actually appear in that
  scenario's ledger rows) — worth it only if a real instance of that mistake
  ever turns up; speculative otherwise.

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
