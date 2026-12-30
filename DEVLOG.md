# Devlog

## 2026-12-30

Closed both items left open on 2026-12-16's list -- `ingest.py` and
`vision.py` were the last two pipeline modules with no dedicated test file:

1. `tests/test_ingest.py`: `extract_document`'s low-text-page detection,
   built against real tiny PDFs generated in-memory with `pymupdf` (a real
   text page, a raster-image-only page, a vector-drawing-only page -- the
   case the module's own docstring calls out as needing no "and has an
   image" condition), plus `rasterize_page`'s on-disk cache and
   `ingest_corpus`/`load_index`'s JSON round trip.
2. `tests/test_vision.py`: `read_identity`/`read_table`'s tolerance of a
   failed or malformed `vision_consensus` call (including a syntactically
   valid JSON list, which `parse_json` alone wouldn't reject), and
   `render_table`'s flattening -- missing fields, `None` cells, a non-list
   row.

Writing `test_vision.py` meant reading every other small helper that takes
raw JSON from a model reply, which turned up `jsonio.parse_json` had no
direct test anywhere despite being the parsing boundary every model-calling
stage relies on (CLAUDE.md #13/#15's whole determinism story rests on "the
reply is JSON and nothing else"). Added `tests/test_jsonio.py` for its fence
stripping, brace/bracket-span fallback, and the final `ValueError`, plus
`read_json`/`write_json`'s round trip with non-ASCII content.

That same pass through the model-facing helpers turned up a real instance of
the project's most-repeated bug class, for the third time: `formula.py`'s
evaluator (2026-12-06) and `pipeline.py`'s fallback cell (2026-12-16) were
both fixed for the same gap -- `isinstance(value, (int, float))` silently
accepts a `bool`, since `bool` is a subclass of `int` in Python --
`extraction.py`'s `read_group_figures()` had the identical gap in its local
`number()` helper. A malformed-but-JSON-valid `"group_capex_stated": true`
reply silently became `group_capex=1.0` instead of falling through to the
PP&E rollforward CLAUDE.md #12 documents; confirmed by hand that the stated
`True` wins over the correct `21,847,362.55` derivation. `compute.py`'s
consumption of the resulting group-figures dict had the same gap one call
site later, so both were fixed together, each with a regression test
reproducing the silent-wrong-number behavior before the fix. This is
exactly the covenant path CLAUDE.md #7/#12 flags as needing `GROUP_CAPEX` to
be right (P5's 6.1), so it is not a cosmetic fix.

Updated the README's "Тесты" section to name `vision.py` among the
stub-client-tested modules and call out `ingest.py` as the one exception
that needs real PDF fixtures instead.

Still no `MODAL_API_KEY` this session, so still no live run against the
public set -- unchanged from every session since 2026-12-06. Test suite:
225 cases (was 206 at the start of today), zero network/API/model calls
throughout. Every module in `covenant_agent/` now has a dedicated test
file except `llm.py`, `metrics.py`, and `config.py`, which the last several
sessions have judged thin enough (mostly data tables and retry/cache
plumbing already exercised indirectly through the modules that call them)
not to be worth one on their own.

Ideas for next time:
- Still the top priority, now seven sessions running: get a
  `MODAL_API_KEY` into the environment and do one full
  `scripts/run_pipeline.py` + `scripts/score_submission.py` pass against
  the public set. A growing amount of pure-logic coverage, including three
  now-fixed instances of the bool-coercion bug, is still unconfirmed to
  compose correctly end to end on a live run.
- `llm.py`'s `KimiClient.vision_consensus()` voting logic (ties broken by
  first-seen, empty/unparseable runs losing the vote, the on-disk cache
  short-circuiting all three runs) is more than plumbing and has no test of
  its own -- worth it specifically for the voting mechanics, not the HTTP
  call itself, using a client whose underlying `.chat()` is stubbed to
  return a fixed sequence of responses.
- Grepped every `isinstance(x, (int, float))` in the codebase while chasing
  this session's instance; the other five call sites (`formula.py` x3,
  `pipeline.py`, both scoring/validation scripts) already exclude `bool`.
  No fourth instance currently exists, but three unrelated instances in
  three sessions is a pattern worth a shared helper (e.g. a one-line
  `is_real_number()` in `metrics.py` or a new `numeric.py`) rather than
  re-deriving the guard at each call site -- next new numeric-from-JSON
  code should use it instead of writing the check inline again.

## 2026-12-16

Closed both items left open on 2026-12-11's list -- classification.py and
extraction.py were the two remaining pipeline modules with no dedicated test
file, both deferred because they call the model directly:

1. `tests/test_classification.py`: `_category_menu`/`_render`'s pure
   formatting, and `_classify_batch`'s full retry matrix -- first-attempt
   success, multi-attempt completion, an unrecognised category discarded, a
   stray txn_id from another batch ignored, exhausted retries falling back to
   `"other"`, a `RuntimeError` retried rather than raised, and the
   cache-only-on-first-attempt rule. `classify_ledger`'s scenario filter and
   empty-batch short-circuit too.
2. `tests/test_extraction.py`: `_covenant_article`/`_covenant_supplement`/
   `_strip_page_markers`'s text slicing, `_ask`'s retry-then-empty-dict
   contract, `read_covenants`'s unknown-quantity flagging against the formula
   catalogue, `_warn_if_transactions_missed`'s cited-but-uncaptured-txn-id
   detection, and `read_group_figures`'s PP&E-rollforward/debt-sum/EBITDA
   derivation -- the rollforward case is pinned to the exact worked example
   in CLAUDE.md #12 (closing 154,050,122.81 / opening 148,028,989.69 /
   depreciation 15,826,229.43 -> group capex 21,847,362.55).

While reading `pipeline.py` to see what the rest of the model-calling stages
still lacked, found that `pipeline.py` itself had no test file either --
`_best_effort_cell`, the fallback-cell generator used when a covenant
couldn't be evaluated, is pure logic with real behavior worth pinning down.
Writing `tests/test_pipeline.py` turned up a real instance of the project's
most-repeated bug class: its numeric check on the covenant's `threshold`,
`isinstance(threshold, (int, float))`, missed that `bool` is a subclass of
`int`, so a `True`/`False` threshold (a malformed-but-JSON-valid model reply)
would be silently coerced to 1.0/0.0 instead of falling back to the intended
0.0 "nothing usable" default. `formula.py` and `validate_submission.py`
already guard against exactly this (DEVLOG 2026-12-06); `pipeline.py` was
just missing the same `and not isinstance(threshold, bool)` check. Fixed
with a regression test that reproduces the bug before the fix.

Also updated the README's "Тесты" section, which still described the suite
as only covering `formula.py`/`ledger.py`/`compute.py`/`evidence.py` --
stale even before today's additions, since `linking.py`'s structural rules
and the scoring/validation scripts already had dedicated test files from
earlier sessions. It now names every module the suite actually reaches.

No `MODAL_API_KEY` this session either, so still no live run against the
public set -- that remains the top item below, now five sessions running.
Test suite: 184 cases (was 133 at the start of today, zero network/API/model
calls throughout).

Ideas for next time:
- Still the top priority: get a `MODAL_API_KEY` into the environment and run
  `scripts/run_pipeline.py` + `scripts/score_submission.py` against the
  public set at least once. A growing amount of pure-logic coverage is no
  substitute for confirming the stages compose correctly end to end.
- The modules now with no dedicated test file: `ingest.py` and `vision.py`
  (both need real PDF fixtures -- pymupdf can generate a tiny one in-test
  without touching the network, so this is tractable, just not started),
  and `llm.py`/`metrics.py`/`config.py`/`jsonio.py` (thin enough that a
  dedicated file may not be worth it on their own).

## 2026-12-11

Worked through the two open items left by 2026-12-09, plus one more test gap
found while reviewing `compute.py` and `evidence.py` end to end:

1. Added `tests/test_classify_one.py` for `linking._classify_one`'s
   structural override rules — the last open item from 2026-12-09.
   `COVENANT_ARTICLE_RE`, `SUPERSEDED_MARKERS`, `TXN_REFERENCE_RE`, and the
   found-accounts-vs-model-account priority logic all outrank the model's
   own verdict, specifically because the model gets them wrong on this
   corpus. Covered with a stub client (no network): the covenant-article
   regex promoting a "decoy" verdict, the superseded-banner window being
   scoped to the document's opening (so a carve-out clause deep in a
   governing agreement isn't mistaken for a supersession notice), all four
   branches of the account-disambiguation priority, and a failed/unparseable
   model call still letting the structural rules run.
2. Found and closed two more untested pure-logic paths in `compute.py`
   while re-reading it for the above: the KYC `subsidiary_threshold_percent`
   / `subsidiary_unrestricted_below` logic behind
   `ASSET_TRANSFERS_TO_UNRESTRICTED_SUBSIDIARIES` (the quantity P9's own 6.1
   needs — DEVLOG finding 14a), and the `REVENUE_Q1..Q4` / `_quarter()` date
   parsing used by revenue-floor covenants. Neither had a single test.
3. `evidence.find_evidence()` tries four adjustment kinds in turn
   (`reclassifications`, `period_exclusions`, `amount_corrections`,
   `fx_settlements`) looking for the one whose removal flips a verdict, but
   only the first kind had a test — added the other three, plus a direct
   test of `_resolve_txn_id`'s category-diff fallback for a reclassification
   disclosed by counterparty + amount rather than by `txn_id`.

Also turned the 2026-12-09 "speculative" idea into a real check rather than
leaving it on the list again: `scripts/validate_submission.py` now takes an
optional `known_txn_ids` set and, when given, requires a non-null
`evidence_txn_id` to actually exist in the ledger, not just match the right
scenario's id shape. It was marked "worth it only if a real instance ever
turns up", but the ledger is already loaded by `run_pipeline.py` and present
in both datasets, so there was no reason to wait for an incident — wired
into both the CLI and `run_pipeline.py`'s end-of-run report, verified by
hand against the public `ground_truth.json` (clean as-is; flags immediately
when one evidence id is corrupted). Also documented `validate_submission.py`
in the README's project-structure section, where it was missing entirely
despite being load-bearing for the assembly step CLAUDE.md describes.

Still true, unchanged from last session: no `MODAL_API_KEY` this session,
so none of this touched the model-calling stages or re-ran the pipeline
against the public set. Test suite is 133 cases (was 119), still zero
network/API/model calls.

Ideas for next time:
- Same as 2026-12-09's top item, now the actual priority: get a
  `MODAL_API_KEY` into the environment well before 9 Aug and do one full
  `scripts/run_pipeline.py` + `scripts/score_submission.py` pass against the
  public set. Several sessions of fixes (formula bool-coercion, declined-
  reclassification evidence, the subsidiary-threshold and FX-settlement
  paths just covered here) have accumulated with no live run to confirm
  they compose correctly end to end.
- `extraction.py` and `classification.py` are the two remaining modules with
  no dedicated test file; both call the model directly rather than being
  pure logic, so a test would need the same stub-client pattern
  `test_classify_one.py` used this session — worth it only for any pure
  pre/post-processing they do around the model call, not for the call
  itself.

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
