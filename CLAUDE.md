# Halyk AI Challenge — Covenant Compliance Agent

## The task, precisely
For each of 12 borrower scenarios (`P1`-`P10`, `B1`, `B4`), for each of 3 financial
covenants (`6.1`, `6.2`, `6.3`), determine:
- `status`: `"COMPLIANT"` or `"BREACH"`
- `actual`: the positive numeric value of the metric the covenant limits (2dp, USD or
  a plain ratio like `1.68`, never `1.68x`)
- `evidence_txn_id`: the ONE transaction whose reclassification/inclusion/exclusion/
  correction *determines* the verdict — not the largest line, not the one that tips
  a running total over a threshold. `null` for ratio/aggregate tests where no single
  txn decides it (these still score on `actual`'s accuracy — see Scoring below).

Output is `submission.json` matching `submission_template.json` exactly (same keys,
nothing added/renamed/removed). Deliverables: `submission.json` + GitHub repo + README.

Full rules: `agentic-bank-public/CASE.ru.md` (source of truth — re-read it, this file
is our working notes, not a replacement).

## Timeline — this drives everything
- Private dataset: **9 Aug 11:00**. Deadline: **9 Aug 14:00**. Three hours, no more.
- Everything below must be built and validated against the PUBLIC set (which ships
  its own `ground_truth.json` — a real answer key, huge advantage) before 9 Aug.
  On 9 Aug: swap the data folder, rerun, spot-check, submit. No new logic that day.

## Data layout (public set, mirror this for the private one)
```
agentic-bank-public/
  CASE.ru.md / CASE.kz.md      — rules (ru/kk)
  master_ledger_2025.csv       — ALL accounts' txns in one table, no category column
  documents/                   — 200 PDFs, opaque hash filenames + 2 noise files
  ground_truth.json            — PUBLIC SET ONLY — answer key, use for validation
  submission_template.json     — exact output schema, scenario_id -> covenant -> cell
```

## Hard-won findings from manual recon of the public set
These are confirmed by direct inspection, not guesses. Assume the private set repeats
the *mechanisms* below with different numbers/names — don't hardcode the specifics,
build logic that rediscovers them.

### 1. The ledger is one table for ~562 accounts; only 12 matter
`txn_id` prefix `TXN-{scenario_id}-####` tells you the scenario directly (e.g.
`TXN-P4-0007`). Each scenario maps 1:1 to exactly one `account_id`
(confirmed: P1=ACC-7801 ... P10=ACC-7810, B1=ACC-7201, B4=ACC-7204). ~55-59 txns per
scenario, ~673 relevant rows out of 1473 total — the rest is noise. Expenses are
negative; `actual` must be reported as a positive magnitude.

### 2. Currency: EUR rows convert via a per-transaction settled USD amount — RESOLVED
15 of the 673 in-scope transactions are EUR. Covenant `actual` values must be USD.

**There is no FX rate table, and there is not meant to be one — stop looking for it.**
The generic "NBK rates on the settlement date" text in loan agreements and in the
audit notes' accounting-policy section (`Примечание 5 — Пересчёт операций в
иностранной валюте`) is boilerplate with no number in it, and it is a decoy.

The real mechanism is in the auditor's **`ДОПОЛНЕНИЕ О СОБЛЮДЕНИИ КОВЕНАНТОВ`**
(covenant supplement) at the end of the audit-notes document:

> `Примечание 9 — Валютные курсы`. Суммы в валютах, отличных от доллара США,
> пересчитываются для целей проверки ковенантов **по курсу фактического расчёта
> по операциям соответствующего периода; отдельная таблица курсов не ведётся.**
> (9.1) Расчёты с контрагентом «Rheinland Katalyse Service GmbH»: счёт на сумму
> **72,146.75 EUR** урегулирован платежом в долларах США в размере **$83,690.23**.

**The disclosure is a RATE, expressed as a settled pair — it is NOT the ledger
row's own amount.** This is the trap inside the trap. The disclosed invoice
(72,146.75 EUR) is a *different, much smaller* figure than the ledger row it
governs (`TXN-P3-0024` = 612,884.25 EUR). Substituting $83,690.23 into the ledger
row is wrong and quietly destroys the covenant. The correct operation is:
```
rate = 83,690.23 / 72,146.75 = 1.16 exactly
ledger row  612,884.25 EUR x 1.16 = 710,945.73 USD
```
Verified: opex 4,218,006.51 + 710,945.73 = 4,928,952.24 → EBITDA 3,175,820.12 →
`5,442,118.93 / 3,175,820.12 = 1.7136` → GT `1.71`. ✓ (Substituting the settled
figure instead gives 1.43 and a COMPLIANT verdict — the wrong status.)

Confirmed only ONE document in the whole public corpus mentions "EUR" at all, and
exactly one EUR row in the whole dataset falls in a category a covenant measures.
The other 14 EUR rows sit in categories their scenario's covenants never touch —
the design discloses FX precisely where it matters and nowhere else. So: extract
BOTH numbers from the disclosure, derive the rate, apply it to that scenario's
foreign-currency rows. Never invent a rate, never use an external source.

### 2a. Some ledger `amount` cells are BLANK — not zero, empty string
Confirmed: `TXN-P7-0033` and `TXN-P8-0031` have `amount=""` in `master_ledger_2025.csv`.
These are real transactions whose figure was "не отражена в выгрузке реестра"
(omitted from the accounting dump); the actual amount is disclosed only in a
supporting document:
- treasury memo (`Служебная записка казначейства`, a doc type not in the original
  4-type model): *"Операция TXN-P7-0033 ... фактическая сумма операции составляет
  $486,204.19 (расход)"*
- audit notes' covenant supplement: *"(8.1) Операция TXN-P8-0031 ... $884,204.16"*

Failure modes to avoid: `float("")` crashes the loader; `float(x or 0)` silently
drops a real expense and understates the metric. Parse as `None`, then require the
document pass to fill it. Both affected scenarios have a covenant that measures the
category the missing row belongs to (P7 taxes, P8 payroll) — this is deliberate.

### 2b. Audit notes contain REJECTED reclassifications next to accepted ones
The covenant supplement mixes adjustments that must be applied with adjustments
that were **considered and declined** — applying a declined one is the trap. Real
example (P10):
> (7.2) Операция TXN-P10-0012, первоначально учтённая как Операционные расходы
> ($118,447.52), **рассматривалась** на предмет возможной переклассификации как
> Страховые премии; по итогам разъяснений руководства **первоначальная
> классификация сохраняется, и корректировка не производится.**

and (8.1) *"была запрошена кредитором и проверена; корректировка не требуется"*.
P10's own covenant 6.1 text spells the rule out: *"Учитываются реклассификации,
принятые аудиторами; реклассификации, **рассмотренные и отклонённые**, в расчёт не
принимаются."* Extract each finding with an explicit `applied: true|false` flag
based on its own wording — never assume that a numbered finding mentioning a
reclassification is one to apply.

Related trap, same shape at document level: the auditor's **interim draft**
(`ПРОЕКТ — ПРОМЕЖУТОЧНАЯ ВЕДОМОСТЬ ... НЕ ЯВЛЯЕТСЯ ОКОНЧАТЕЛЬНОЙ ПОЗИЦИЕЙ`)
contains a reclassification that the **final** agreed-procedures report drops. Only
the final report governs (see #3 — same supersession mechanic as loan agreements).

### 3. Every scenario has TWO loan-agreement PDFs — one is explicitly invalid
Confirmed for all 12 scenarios: one copy is watermarked in-text
`"НЕДЕЙСТВУЮЩАЯ РЕДАКЦИЯ (20XX г.). Заменена и изложена в новой редакции действующим
Договором текущего периода. НЕ ПРИМЕНЯЕТСЯ."` — check for this marker (or absence of
it) before trusting ANY covenant text pulled from a loan agreement. The general
`documents/` archive note also warns outdated/previous revisions are mixed in on
purpose; only the current reporting-period revision governs. Don't assume "most
recent by filename" — filenames are opaque hashes with no ordering meaning.

### 4. Company names are deliberately near-duplicates across scenarios
`P3 = "Shymkent Refinery Services JSC"` vs `B4 = "Shymkent Refinery JSC"`.
`P5 = "Ekibastuz Power Services JSC"` vs `B1 = "Ekibastuz Energy JSC"`.
**Never link a document to a scenario by fuzzy/partial company-name matching.**
Establish the canonical company name for each scenario ONCE from its (verified
current, non-superseded) loan agreement, which states both the name and the
`account_id` together in the preamble. Use exact `account_id` as the real join key;
use the exact company name only as a secondary cross-check.

### 5. Account codes in stylized headers can defeat naive regex
Document titles/headers are typeset with letter-spacing that survives text
extraction as literal spaces: `"A C C - 7 8 0 4"` instead of `"ACC-7804"`. A plain
`ACC-\d+` regex will silently miss these (confirmed: one audit-notes doc's ONLY
account reference was in a letter-spaced header; the body never repeats it in
normal spacing). Strip whitespace from candidate substrings before matching, and
don't rely on regex alone — corroborate with company name and content.

### 6. Some evidentiary tables are embedded as RASTER IMAGES, not text
Confirmed via `pdftotext`, `pdftotext -layout`, and `pdfplumber` (word- and
table-extraction) on an audit-notes "Примечание 8 — Корректировки EBITDA" page:
all three return essentially nothing (pdfplumber found exactly 1 text object — the
page footer number — and one embedded image covering the whole page). The one-off
EBITDA add-back items, their amounts, and the materiality threshold ($ minimum
before an item counts) were only visible by **rasterizing the page and reading it
visually** (`pdftoppm`). This is the single biggest silent-failure risk in this
dataset: a text-only pipeline will get zero data here with no error thrown.
**Mandatory**: rasterize every page of every account-linked PDF (150dpi is enough)
and either vision-read it or OCR it — don't trust "pdftotext returned little/nothing"
to mean "nothing there." Cross-check page-by-page: if extracted word count is near
zero on a page that isn't blank in the raster, that page is image-only.

### 7. Covenant formulas are bespoke per scenario, not standardized by slot number
Slot `6.1`/`6.2`/`6.3` is a position in the template, NOT a fixed metric. Observed
across just 3 scenarios so far:
- P4: 6.1 = min Adjusted-EBITDA/Revenue ratio; 6.2 = max CapEx category spend ($);
  6.3 = max related-party payments as % of revenue.
- B1: 6.1 = min interest coverage ratio (EBITDA/Interest Expense, with auditor
  reclassifications folded into Interest Expense); 6.2 = max of two *specific named*
  overhead lines individually (payroll OR utilities, whichever is larger — NOT their
  sum); 6.3 = max related-party payments as an absolute $ amount (not a ratio).
- P5: 6.1 = max ratio of **Group-consolidated** CapEx to the Borrower's own EBITDA
  (needs parent/group-level data, possibly not derivable from this borrower's ledger
  rows alone — go hunting); 6.2 = min revenue by category (a floor, not a ceiling);
  6.3 = max related-party payments, absolute $.
**Read and parse each scenario's Статья 6 (Article 6) text individually.** Extract,
per covenant: the metric definition in the document's own words, direction (min/max),
threshold + unit (ratio vs $), and any special aggregation rule (single largest line
vs sum vs group-level vs category floor). Do not write one formula and apply it to
all 12×3 cells.

### 8. Related-party status is a disclosed ownership threshold, not a name guess
KYC dossiers contain an ownership table + an explicit rule, e.g. "entities where the
Group holds ≥30.0% of voting rights are related parties for purposes of the
Agreement." Sample table had entries at 28.6%, 33.4%, 7.3% — i.e. values placed
deliberately straddling the threshold. Loan agreements are explicit that affiliation
is decided by this KYC-disclosed policy, **not by the ledger description's wording**.
Build the related-party counterparty list per scenario from the KYC dossier's table
+ threshold, then match ledger counterparties against it exactly.

### 9. "Agreed-Upon Procedures" reports contain explicit txn reclassifications
Separate from the audit notes, some scenarios have a distinct
"Отчёт о выполнении согласованных процедур" document with numbered findings like:
*"$592,296.10 paid to [Counterparty], originally booked as Consulting Services,
reclassified for covenant purposes as Interest Expense — rationale: [...]"*.
These override the ledger's free-text `description`-based categorization and are
exactly the kind of single determinative fact that makes `evidence_txn_id`
non-null. Always cross-reference counterparty name + amount from these findings
against the ledger to locate the exact `txn_id`.

### 10. ~150 of the 200 PDFs are pure decoys — but some carry a real company name anyway
Marketing brand guides, vehicle/travel policy, remote-work HR policy, meeting
protocols, generic (non-client-specific) compliance procedures — all irrelevant to
covenants. Some decoys are even branded with a real scenario company's name (e.g.
internal draft notes for "Karaganda Logistics Terminal JSC") while containing
nothing financially relevant — so **matching a company name is necessary but not
sufficient**; still need a content/type classification pass (loan agreement / audit
notes / agreed-upon-procedures / KYC dossier vs everything else) before trusting a
document as evidence.

## Architecture
1. **Ingest**: `pdftotext -layout` every PDF AND rasterize every page (150dpi).
   Flag pages with near-zero extracted text as image-only → vision/OCR pass.
2. **Classify & link**: per document, determine doc type (loan agreement
   current/superseded, audit notes, agreed-upon-procedures, KYC dossier, decoy) and
   the scenario it belongs to (via account_id, whitespace-tolerant regex, cross-
   checked by company name established from that scenario's current loan agreement).
3. **Per-scenario covenant specs**: parse each scenario's Статья 6 into 3 structured
   specs (metric definition, direction, threshold, unit, special aggregation rules)
   — read fresh per scenario, no shared template.
4. **Per-scenario supporting facts**: related-party list + threshold (from KYC),
   one-off EBITDA items + materiality floor (from audit notes, vision-read if
   image-embedded), explicit reclassification findings (from agreed-upon-procedures
   reports), FX handling for any EUR rows.
5. **Compute**: filter ledger to the scenario's account_id, apply FX conversion,
   apply reclassifications, tag related-party rows, compute each covenant's `actual`
   per its own formula (code does the arithmetic, not the LLM), derive `status`,
   and — only where the spec's `evidence_txn_id` key would plausibly be non-null —
   identify the single decisive txn (remove it mentally: does the verdict flip?).
6. **Validate**: run `scripts/score_submission.py submission.json
   agentic-bank-public/ground_truth.json` after every change. Don't stop at "status
   right" — `actual` is scored on a decaying scale (full credit at exact match, zero
   at ≥5% relative error), and null-evidence cells still earn/lose their 0.20 riding
   on `actual`'s accuracy. Get precise, not just directionally right.
7. **Assemble**: fill `submission_template.json`'s exact keys, nothing more/less;
   validate it's parseable JSON with correct types before submitting.

## Validation harness
`scripts/score_submission.py` replicates the published per-cell scoring formula
(status 0.50 / actual 0.30 decaying / evidence 0.20, with the null-evidence-decays-
with-actual rule) and prints a per-cell, per-scenario, and overall breakdown against
`ground_truth.json`. The organizers apply an undisclosed complexity weighting on top
of this for the real leaderboard score — treat this script's output as a strong
relative signal for iterating, not the literal final number.

**Use `ground_truth.json` to validate logic, not to memorize answers.** The private
set will have different companies, numbers, and probably different specific
covenant wordings — a pipeline that hardcodes anything from these 36 public cells
will fail silently on 9 Aug. Everything above should be implemented as *general*
document-understanding + computation logic that would rediscover these same 36
answers from scratch, not as lookups.

## Contest-level ranking (separate from per-cell scoring above)
Winners are decided in this strict priority order:
1. **Total points** — the per-cell formula above, weighted by complexity, summed.
   This dominates everything else; optimize accuracy first, always.
2. **Submission time** — tiebreaker ONLY, and only among equal point totals. Being
   fast does not buy points on its own — a slower, more accurate run beats a fast,
   sloppy one every time. Implication: don't cut validation corners just to submit
   sooner. But it does mean once the pipeline is validated and stable, there's no
   reason to sit on a finished, correct submission — send it rather than keep
   fiddling on marginal gains close to the 14:00 wall.
3. **Code/architecture quality** — readability, justified design choices, quality
   of implementation. Graded on the actual submitted repo, so the exploratory/
   throwaway code from the recon phase should NOT be what ships — leave real time
   before 9 Aug to clean up, structure into proper modules, write a real README, and
   make sure the reasoning trace / evidence chain (already planned above) is legible
   as documentation of *why* an answer was reached, not just debug noise.

**Practical consequence for the 3-hour window on 9 Aug**: the goal is not "run as
fast as possible." It's "run the same validated pipeline unattended, watch it
complete, spot-check a handful of cells by hand against the source documents, then
submit with real margin before 14:00" — not a photo finish. Budget roughly: run
time first, then a fixed spot-check budget, then submit-and-stop rather than
optimize-until-the-buzzer.

## Open items to resolve before 9 Aug
- [x] EUR→USD conversion source — RESOLVED, see #2. Per-transaction settled USD
      in the auditor's covenant supplement. No rate table exists by design.
- [x] Document-type inventory — RESOLVED, see #11. Six evidence types, not four,
      and the count per scenario legitimately varies from 3 to 5.
- [x] P5-style "group-consolidated" data — RESOLVED, see #12. The parent's
      consolidated report is in the corpus, carries NO account code, and the
      figure must be *derived* from a PP&E rollforward rather than read off.
- [ ] Determinism: text prompts are byte-reproducible only when the answer is
      short and typed; **vision reads are not reproducible at all** and need
      3-run consensus (see #13). Re-check this on the private set's first run.

### 11. The evidence-document inventory is SIX types, and per-scenario counts vary
Confirmed by classifying all 200 public PDFs (0 non-decoy left unlinked):
`loan_agreement` (12 governing + 12 superseded), `audit_notes` (12), `kyc_dossier`
(12), `agreed_procedures` (1 final + 5 interim drafts), `group_report` (1),
`treasury_memo`/other borrower records (1), decoys (144).

Two corrections to the original 4-type assumption:
- **Not every scenario has an agreed-procedures report.** Only one scenario (B1)
  has a *final* one; five others have only a superseded interim draft, which must
  be discarded, leaving them with nothing. Don't treat a missing AUP as a
  pipeline failure.
- **A relevant document can carry no account code and no borrower name in a
  header** (see #12). Filtering the corpus to "docs containing ACC-####" finds 66
  of the 67 relevant documents and silently loses the one that decides P5's 6.1.

### 12. Group/consolidated figures: separate parent doc, and DERIVED not stated
P5's 6.1 needs "Group CapEx". The source is a `CONSOLIDATED ANNUAL REPORT` for the
**parent** (`Sarybel Energy Holding JSC`) — a document with **no `ACC-` code
anywhere**, linkable only by the borrower's exact canonical name appearing in its
segment note. It is also the only in-scope doc written in English.

The report does **not state CapEx**. It gives a PP&E rollforward, from which:
```
group capex = closing NBV - opening NBV + depreciation charge
            = 154,050,122.81 - 148,028,989.69 + 15,826,229.43 = 21,847,362.55
```
(the report also says "no disposals during the year", which is what makes this
rollforward closed-form — check for that statement before using it).
Cross-check: `21,847,362.55 / EBITDA 2,312,216.15 = 9.4487` → GT `9.45`. ✓
Note the two figure formats in this doc: the statements are in **thousands**
($92,418,000 style) while the rollforward note is in exact dollars — use the note.

### 14. Three aggregation rules that are invisible until you check the arithmetic
Each of these was found by hand-checking a cell whose `status` was right but whose
`actual` was wrong — they do not announce themselves anywhere in the documents.

**(a) CapEx includes capital assets transferred OUT to a subsidiary.** P9's 6.1
is `transfers to unrestricted subs / total CapEx`. Counting only "Purchase of ..."
rows in the denominator gives 0.35; including the two `Transfer of ... equipment
to subsidiary` rows gives `418,204.37 / (1,204,663.28 + 720,323.01) = 0.2173` →
GT `0.22`. ✓ Capital leaving the borrower is capital spending either way. This
only shows up in the one scenario that has transfers, so it is easy to miss.

**(b) An EBITDA add-back only counts if the item was actually deducted.** The
auditor's `Примечание 8` table lists *candidates*, not conclusions. P4's table has
three items; one is below the materiality floor, and a second
(`Demurrage dispute arbitration`, $342,905.28) is booked as professional fees, not
operating expenses — so it never reduced EBITDA and adding it back would overstate
earnings. Only `Flood remediation` ($481,247.63) qualifies:
`(7,004,318.47 - 5,164,248.76 + 481,247.63) / 7,004,318.47 = 0.3314` → GT `0.33`. ✓
Rule: match each listed item back to its ledger row and require that row to sit in
the category the metric subtracts.

**(c) Refunds must not net against expenses — and sign handles this for free.**
Expenses are negative and every refund/rebate/credit/deposit-return is positive,
so summing only the *negative* rows of a category excludes reversals without
anyone having to classify "is this a reversal". Equally, `revenue` must be only
genuine sales settlements: "VAT refund received", "Rent deposit returned",
"Insurance broker rebate" and "Payroll advance recovered" are all large positive
rows planted to be mistaken for revenue.

### 15. Kimi K3 is a REASONING model here — `max_tokens` must cover the thinking
This is the single most damaging thing to get wrong, and it fails silently.

The Modal endpoint returns `reasoning_content` alongside `content`, and the
reasoning tokens are **charged against `max_tokens`**. If the budget only fits
the answer, the model spends it all thinking and returns:
```
finish_reason = "length"
content       = ''            <- empty string, NOT an error
reasoning_tokens = 301        (of a 300-token budget)
```
No exception, no warning — just nothing, which a naive client happily treats as
"the document contained no adjustments".

Damage traced back to this one cause:
- 75 of 200 documents failed to classify at `max_tokens=300`;
- vision page-identity reads came back empty 3 runs in 4 at 200–400 tokens
  (originally misdiagnosed as "vision is nondeterministic");
- P4's whole EBITDA add-back table extracted as "no adjustments found";
- **125 cache entries** were poisoned with empty strings in a single build,
  because an empty `content or ""` was being written to the cache as a success
  and replayed forever after.

Rules now baked in, and worth re-checking first thing on the private set:
1. Budget generously — 3000–8000 tokens even for a one-line JSON answer.
2. On empty content, **double `max_tokens` and retry** rather than retrying the
   same request; the amount of reasoning varies per document, so a fixed budget
   is a guess.
3. **Never cache an empty completion.**
4. Treat "the model found nothing in this document" as a claim to verify against
   the raw text, never as a fact.

A useful diagnostic: print `finish_reason` and `usage.reasoning_tokens`. If
`finish_reason == "length"` with empty content, it is always this.

### 17. Offering the model a vague catch-all role poisons downstream extraction
A `borrower_records` role ("any other borrower document with specific financial
facts") was added to the document-classification menu to catch the treasury memo.
It caught **31 decoys** as well — borrower-branded housekeeping and admin manuals
are, literally read, "documents of the borrower". They were then pooled into the
adjustment-extraction prompt for their scenario, and a few thousand characters of
irrelevant text was enough for B4's genuine period exclusion to be missed, with
well-formed empty lists returned instead. One cell silently flipped
BREACH→COMPLIANT.

Two rules came out of this and both generalise:
- **Promote documents by fact, not by opinion.** The role is no longer offered in
  the prompt at all; a document is promoted to `borrower_records` only by the
  deterministic rule that it *cites a ledger transaction id*. Citing a txn id is
  a property of the text; "is this financially relevant" is a judgement call the
  model gets wrong in the permissive direction.
- **Extract per document, then merge.** Never concatenate several documents into
  one extraction prompt. A single noisy source degrades the reading of every
  other source it is pooled with.

Also added: after extraction, any transaction id that appears in a disclosure
document but in none of the extracted findings is recorded in the trace as an
`unresolved_reference`. An incomplete extraction otherwise looks exactly like a
clean one — empty lists, no error.

### 16. Known discrepancy in the PUBLIC key: P4 6.3
P4's 6.3 is `related-party payments / revenue`, limit `0.04x`. The ledger has
exactly one related-party payment (`TXN-P4-0048`, $288,417.52 to Aral Capital
Partners LLP, 33.4% vs a 30.0% KYC threshold) and exactly one revenue row
(`TXN-P4-0043`, $7,004,318.47). That is `0.041177`, which exceeds `0.04` → BREACH.
**`ground_truth.json` says COMPLIANT.** Re-checked: threshold is 0.04 in the
governing revision (0.04 in the superseded one too), no carve-out anywhere in the
agreement, no reclassification, no exclusion, no second revenue or related-party
row. P8's 6.3 is the identical clause at the identical limit with `0.043390` and
the key calls that BREACH, so no rounding rule reconciles the two.

Ruled out explicitly, so this does not get re-litigated on 9 Aug:
- **Threshold trap?** No. P4's KYC lists `Aral Capital Partners, LLP` at **33.4%**
  against a stated **"30.0% и более"** rule, so it is genuinely a related party.
  Verified in the text layer *and* by rasterizing the page, in case the rendered
  table disagreed with the text (the near-threshold decoy is `Aktobe Elevator
  Services LLP` at 28.6%, correctly excluded).
- **A note elsewhere in P4's document set?** No. `"Aral Capital"` appears in
  exactly ONE document in all 200 — P4's own KYC. The amount `288,417.52`,
  the id `TXN-P4-0048`, and in fact *any* `TXN-P4-*` reference appear in **no
  document anywhere in the corpus**. P4's full set is two loan agreements (one
  superseded), audit notes (EBITDA table only), the KYC, and one
  compliance-procedure decoy. Nothing comments on this payment.

**Do not "fix" this with a tolerance band.** Any tolerance wide enough to make P4
compliant (≥2.94%) also swallows P2's 6.1, which sits 1.67% under its limit and is
a genuine BREACH — so a tolerance loses at least as much as it gains here, and
would be actively dangerous on the private set. Strict comparison decides 34 of the
36 boundaries correctly and is what the contract text says. Left as-is deliberately.

### 13. Determinism on this endpoint depends on OUTPUT SHAPE, measured not assumed
`scripts/determinism_check.py`, temperature=0/top_p=1, same prompt repeated:
- **Long free-form prose → NOT reproducible** (3 runs: 553/264/450 chars, all differ).
- **Short typed JSON → byte-identical** across 5 runs.
- **Vision reads → NOT reproducible even when typed.** A table read differed 1 run
  in 4; a page-identity read returned an **empty string 3 runs in 4**.

Consequences baked into the pipeline: every prompt emits JSON only, never prose;
"transcribe this whole page" was removed in favour of two short typed reads
(identity, table); and all vision calls go through 3-run **consensus voting on the
parsed JSON** (empty/unparseable replies lose the vote) rather than relying on a
cache, which would only freeze whichever answer arrived first — including an empty
one.
