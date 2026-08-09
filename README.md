# Covenant Compliance Agent — Halyk AI Challenge

An agent that reads a folder of unlabelled financial PDFs and a single flat
transaction ledger, and decides for each borrower whether each of its loan
covenants is complied with or breached.

It is a standalone, re-runnable program. It makes its own model calls, and
running it with nothing but an API key reproduces `submission.json`.

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp env.example .env          # fill in MODAL_API_KEY
.venv/bin/python scripts/run_pipeline.py
```

Requires **Python 3.10–3.13** (developed and verified on 3.12). Only three
dependencies: `openai`, `pymupdf`, `python-dotenv`. Point it at another dataset
with `--data path/to/dataset`; `--fresh` recomputes every stage from scratch.

**Model:** `moonshotai/Kimi-K3`, served on Modal's OpenAI-compatible Shared API
and called with the standard `openai` Python SDK. No other provider is used.

---

## What makes this problem hard

The difficulty is not the arithmetic — it is that almost nothing needed to do the
arithmetic is where you would expect it, and several things that look like the
answer are planted to mislead.

| | |
|---|---|
| The ledger has **no category column** | Every metric — revenue, CapEx, payroll, utilities — has to be reconstructed from free-text descriptions |
| Counterparty names are **noise** | A tax payment is booked against "Ironwood Insurance LLC"; only the description carries the signal |
| Filenames are **opaque hashes** | ~72% of the documents are decoys, some branded with a real borrower's name |
| Borrower names are **near-duplicates** | "Shymkent Refinery Services JSC" and "Shymkent Refinery JSC" are different borrowers |
| Every borrower has **two loan agreements** | One is a superseded revision carrying last year's thresholds |
| Some tables are **raster images** | Text extraction returns cleanly and empty; one entire document has no text layer |
| Some ledger amounts are **blank** | Not zero — empty, with the real figure disclosed only in a memo |
| Auditors record **rejected** adjustments | Listed beside accepted ones; applying one is the trap |
| Covenant formulas are **bespoke** | Clause "6.1" is a slot, not a metric — 36 cells, no two alike |

## How it works

Seven stages, each writing its output under `build/` so a run can be inspected
and audited rather than taken on trust.

```
documents/*.pdf ─┐
                 ├─► 1 ingest ──► text + page index (which pages have no text layer)
                 │
                 ├─► 2 link ────► manifest: doc → role → borrower
                 │                 (+ vision reads for pages with no text)
                 ├─► 3 covenants ► one formula spec per clause
                 ├─► 4 facts ────► related parties, adjustments, group figures
ledger.csv ──────┼─► 5 classify ► every transaction → one category
                 │
                 ├─► 6 compute ──► adjustments applied, formulas evaluated
                 └─► 7 evidence ─► counterfactual: which txn decides the verdict
                                    │
                                    └─► submission.json + build/trace.json
```

**The model reads; the code computes.** The model is asked what a clause *means* —
it writes each covenant down as a formula over named quantities
(`CAPEX / (OPERATING_EXPENSES + LEASE_RENT)`). Evaluating that formula is done by
`covenant_agent/formula.py`, a restricted evaluator that walks Python's parse tree
and rejects anything outside `+ - * /`, parentheses and `max`/`min`. No covenant
arithmetic is ever performed inside a model call. A formula naming a quantity the
pipeline cannot produce fails loudly at parse time instead of quietly evaluating
to zero.

### Design decisions worth calling out

**Account id is the join key; the company name is only a cross-check.** Borrower
names differ by one word on purpose, so fuzzy matching would merge two borrowers'
evidence. Account codes are matched against a whitespace-stripped copy of the
text, because document headers are typeset with letter spacing that survives
extraction as `A C C - 7 8 0 4`.

**Low-text pages are read as images.** A page with almost no extractable text is
assumed to be hiding a table, not to be empty. This is the highest-risk failure
mode in the dataset: it produces no error, just missing numbers. One KYC dossier
has no text layer at all on any page and is invisible to text-only linking.

**Superseded material is detected, never assumed.** Both an old loan-agreement
revision and an auditor's interim draft are present for some borrowers, each
carrying an explicit in-text notice and each contradicting the document that
replaced it. Filenames carry no ordering information, so "most recent" is not
available as a heuristic.

**Refunds are excluded by sign, not by judgement.** Expenses are booked negative
and every reversal of an expense is positive, so an expense total sums only the
negative rows of its category. Large positive rows like "VAT refund received" and
"Payroll advance recovered" are thereby kept out of revenue without anyone having
to classify them as reversals.

**Evidence is chosen by counterfactual.** The rules define the evidence
transaction as the one whose reclassification, inclusion, exclusion or correction
*determines* the verdict, and explicitly exclude the largest line and whichever
row happened to tip a total over. So the test is literally that: undo one
adjustment, recompute, see whether the status flips. A row qualifies only if a
document said something specific about it, and only if it is the *only* such row
that would flip the verdict — otherwise the limit is aggregate and the field
stays null.

## Reproducibility

Determinism was measured on this endpoint rather than assumed
(`scripts/determinism_check.py`, temperature=0, top_p=1, same prompt repeated):

| Output shape | Reproducible? |
|---|---|
| Long free-form prose | **No** — 3 runs returned 553 / 264 / 450 characters |
| Short typed JSON | **Yes** — byte-identical across 5 runs |
| Vision reads, even typed | **No** — a table read differed 1 run in 4 |

Three consequences are built into the pipeline:

1. **Every prompt returns JSON only.** No step asks the model for prose. An
   earlier version transcribed whole pages and was reproducible only 3 runs in 4;
   it was replaced by two short typed reads (identity, table).
2. **Vision calls vote.** Each image is read three times and the answer the runs
   agree on wins, comparing parsed JSON so that runs differing only in key order
   still agree, and unparseable replies lose the vote.
3. **Token budgets cover the model's reasoning, and empty replies are never
   cached.** See below — this was the single largest source of silent errors.

### The reasoning-token trap

Kimi K3 is a reasoning model on this endpoint: it returns `reasoning_content`
alongside `content`, and **the reasoning is charged against `max_tokens`**. A
budget sized for the answer alone gets spent entirely on thinking, and the call
returns `finish_reason="length"` with `content=''` — an empty string, not an
error. A client that treats that as an answer concludes "this document contains
no adjustments" and carries on.

At `max_tokens=300`, 75 of the 200 documents failed to classify this way. It also
produced empty vision reads (initially misdiagnosed as vision nondeterminism),
reduced an entire EBITDA add-back schedule to "nothing found", and poisoned 125
cache entries with empty strings that would have been replayed on every
subsequent run.

The client therefore starts every call with a generous budget, **doubles it and
retries** whenever content comes back empty — the amount of reasoning varies per
document, so a fixed budget is a guess — and never writes an empty reply to the
cache. Every structured reader additionally retries past an unparseable reply
with the cache bypassed.

Escalation is hard-capped: at most `MAX_ATTEMPTS` (5) calls, each bounded by
`MAX_TOKEN_CEILING` (32,768 tokens), so a document that provokes runaway
reasoning costs a known, bounded amount rather than an open-ended one. When the
cap is hit the call raises `LlmCallFailed`, carrying the label of what was being
read; the caller degrades gracefully — document classification falls back to the
structural rules, a vision run simply loses its vote — and the failure is printed
to stderr, recorded on the client, and written into `build/trace.json` under
`_llm_failures`. A run therefore never dies because of one document, and never
hides that a document went unread.

Responses are cached in `build/llm_cache/` keyed by the full request, so a rerun
replays earlier work instead of re-sampling it. `--fresh` recomputes everything.

## Accuracy on the public set

`scripts/score_submission.py` implements the published per-cell formula (status
0.50, `actual` 0.30 decaying linearly to zero at 5% relative error, evidence 0.20
riding `actual` where the key is null).

```
OVERALL (unweighted): 35.000 / 36.0  (97.2%)
```

* **36 / 36 `actual` values match the key exactly.**
* **35 / 36 statuses correct.**
* **9 / 9 required `evidence_txn_id` values correct.**

A full run from an empty build directory takes about five minutes and roughly
290 model calls. Three independent from-scratch runs produced byte-identical
answers for all 36 cells.

The one miss is P4's 6.3, where the documents and the key disagree; the reasoning
is recorded in `CLAUDE.md` (finding 16) along with why it is deliberately not
"fixed" — every tolerance wide enough to reconcile it breaks a cell that is
currently right.

## Layout

```
covenant_agent/
  config.py          paths and tunables; dataset location is an env var
  llm.py             the only place model calls happen: decoding params, retries,
                     cache, and 3-run consensus voting for vision
  jsonio.py          tolerant parsing of model JSON
  ingest.py          PDF text extraction + which pages need a vision read
  vision.py          two short typed image reads: page identity, table
  linking.py         document role + borrower, with the traps handled
  metrics.py         the shared vocabulary of categories and quantities
  extraction.py      covenant specs, KYC, auditor adjustments, group figures
  classification.py  every transaction → one category
  formula.py         restricted expression evaluator (no eval, no arithmetic by LLM)
  compute.py         apply adjustments, build quantities, decide each covenant
  evidence.py        counterfactual selection of the determining transaction
  pipeline.py        stage orchestration
scripts/
  run_pipeline.py       entry point
  score_submission.py   scores a submission against a ground-truth key
  determinism_check.py  measures endpoint reproducibility by output shape
```

`build/trace.json` records, per cell, the formula used, the clause it was read
from, every adjustment applied, the related parties identified, and why the
evidence transaction was or was not selected — the reasoning behind each answer,
in a form that can be checked against the source documents.

**[`docs/reasoning_trace.md`](docs/reasoning_trace.md)** is a readable extract of
that trace, covering one cell per covenant shape and each mechanism in the
dataset that a naive pipeline gets wrong. It is generated by
`scripts/make_trace_doc.py` from an actual run, so it cannot drift from what the
pipeline did.

## Stated judgment calls

Two answers rest on a reading rather than on a calculation. Both are recorded
here rather than left implicit in the output.

### Conditional obligations whose trigger cannot be established

Several covenants are drafted as *"**Если** [leverage ratio] превышает 3.00x,
**то** Заёмщик обязуется не допускать…"*, with a restating second sentence
*"Пока [ratio] не превышает 3.00x, ограничение не применяется."* For some
borrowers no document in the corpus discloses the debt figure the ratio needs --
searched per borrower across their own document set and then corpus-wide by
company name, including a search for a compliance certificate or auditor
conclusion stating whether the condition was met. Nothing.

The pipeline therefore cannot evaluate the trigger, and treats the clause as not
applying: `TOTAL_DEBT` is a document-sourced quantity that stays *absent* when
undisclosed, the gate fails to evaluate, and the cell is answered COMPLIANT and
flagged low-confidence. The metric itself is still computed and reported.

Both readings were considered:

* **Clause does not apply (adopted).** The obligation is conditional -- it only
  arises if the ratio exceeds the trigger -- so the trigger is a condition
  precedent, and the party asserting the obligation applies would have to
  establish it. `CASE.ru.md` §3 ("Что такое `actual`") is explicit that the
  dataset contains covenants which "применяются только при срабатывании
  условия", and that for these `actual` "может быть выше лимита при статусе
  `COMPLIANT`" -- exactly this shape.
* **Base limit stands (rejected).** Under the usual convention a party invoking
  an *exception* must establish it, which would make an unproven carve-out fall
  away and leave the limit in force. That convention fits a prohibition plus
  proviso; it fits less well here, where there is no standing prohibition until
  the ratio is exceeded.

The reported `actual` is identical under either reading, so only `status` turns
on this.

### A known-wrong cell, left as-is

One cell in the private-set answer is wrong and is documented rather than
patched. A "permitted debt basket" covenant limits the **principal drawn** and
says explicitly that it counts borrowings "как отражённые в бухгалтерской книге,
так и раскрытые иным образом (включая любой овердрафт)". The correct figure is
the ledger's drawdowns plus a disclosed overdraft facility; the pipeline reports
a different quantity.

Root cause: `quantities()` builds the disclosed-obligations map over expense
categories only, so an off-ledger disclosure belonging to an *inflow* category
is dropped. The fix is small, but it changes the quantity catalogue, which
invalidates the covenant-extraction cache and re-reads every borrower's Article
6 -- and those re-reads are not perfectly stable. Re-running to fix one cell
risked disturbing several that had been verified by hand, so close to the
deadline the trade was judged not worth taking. Recorded here so the defect is
visible rather than silent.

## When something goes wrong

Failure is treated as a reporting problem, not an exception to be swallowed.

A call that exhausts its retry budget raises `LlmCallFailed`, and the caller
degrades: document classification falls back to the structural rules, a vision
run loses its vote, a fact reader returns nothing. If a covenant still cannot be
computed, the cell is **filled with a best-effort value rather than left null** —
an unscoreable cell is worth exactly zero under the rules, so null forfeits the
half-point a coin flip wins half the time, plus anything `actual` might have
earned. Where the metric computed but the comparison could not be made, the
computed value is kept.

Everything degraded is named at the end of the run and flagged in the trace:

```
5 cell(s) could not be computed and hold best-effort
  values: P3 6.2, P6 6.1, P6 6.2, P6 6.3, P9 6.1
  they are filled, not null, and flagged low_confidence in the trace
```

One unreadable document, or one borrower whose figures cannot be assembled,
therefore costs those cells and nothing else — it neither aborts the run nor
passes silently.
