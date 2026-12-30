"""Stage 5 — apply the disclosed adjustments, then compute each covenant.

The ledger is not taken at face value. Before anything is summed, five kinds of
disclosed correction are applied to a working copy of the borrower's rows:

* **amount corrections** for rows the accounting dump exported blank,
* **settled-USD figures** for foreign-currency rows (there is no rate table in
  this dataset; the auditor discloses what each one actually settled at),
* **period exclusions** for rows the auditor moved out of the covenant period,
* **reclassifications** the auditor *accepted* -- and only those; findings the
  auditor considered and declined are recorded with ``applied: false`` and are
  deliberately skipped,
* **off-ledger obligations** disclosed in the notes but never booked.

Only then are the category totals formed and each clause's own formula
evaluated. All arithmetic happens here, in code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .formula import FormulaError, evaluate
from .ledger import Transaction, transactions_for
from .metrics import (
    DERIVED_QUANTITIES,
    DOCUMENT_SOURCED_QUANTITIES,
    EXPENSE_CATEGORIES,
    EXPENSE_QUANTITIES,
    INFLOW_QUANTITIES,
    disclosed_quantity,
)


@dataclass
class Adjusted:
    """A borrower's transactions after disclosed corrections, with an audit trail."""

    transactions: list[Transaction]
    categories: dict[str, str]
    excluded: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)
    reclassified: dict[str, tuple[str, str]] = field(default_factory=dict)
    related_parties: set[str] = field(default_factory=set)
    unrestricted_subsidiaries: set[str] = field(default_factory=set)

    def active(self) -> list[Transaction]:
        return [t for t in self.transactions if t.txn_id not in self.excluded]


def normalise_entity(name: str | None) -> str:
    """Compare counterparty names by their words alone.

    The same entity is written "Aktau Holdings L.L.P." in the ledger and "Aktau
    Holdings LLP" in the KYC dossier. Punctuation and case vary; the words do
    not. Matching stays exact on those words -- borrower names in this dataset
    differ by a single word on purpose, so fuzzy matching would merge entities
    that are meant to stay distinct.

    Punctuation is *deleted* rather than turned into a space, because the
    difference between the two spellings of a legal form is punctuation:
    "L.L.P." has to collapse to "llp", and replacing the dots with spaces would
    give "l l p" and silently fail to match a related party.
    """
    if not name:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", name.lower())).strip()


def _match_transaction(
    transactions: list[Transaction], txn_id=None, counterparty=None, amount=None
) -> Transaction | None:
    """Locate the row a disclosure refers to, by id or by counterparty+amount."""
    if txn_id:
        for t in transactions:
            if t.txn_id == txn_id:
                return t
    candidates = transactions
    if counterparty:
        target = normalise_entity(counterparty)
        candidates = [t for t in candidates if normalise_entity(t.counterparty) == target]
    if amount is not None:
        candidates = [
            t for t in candidates if t.amount is not None and abs(abs(t.amount) - abs(amount)) < 0.01
        ]
    return candidates[0] if len(candidates) == 1 else None


def apply_adjustments(scenario_id: str, facts: dict, categories: dict[str, str]) -> Adjusted:
    transactions = list(transactions_for(scenario_id))
    adjustments = facts.get("adjustments") or {}
    state = Adjusted(transactions=transactions, categories=dict(categories))

    # --- amounts the accounting dump left blank ---------------------------
    for correction in adjustments.get("amount_corrections") or []:
        target = _match_transaction(transactions, correction.get("txn_id"))
        if not target or correction.get("amount") is None:
            continue
        magnitude = abs(float(correction["amount"]))
        signed = -magnitude if correction.get("is_expense", target.amount is None) else magnitude
        transactions[transactions.index(target)] = replace(target, amount=signed)
        state.notes.append(f"{target.txn_id}: amount supplied from disclosure ({signed:,.2f})")

    # --- foreign currency --------------------------------------------------
    # There is no rate table in this dataset and none is meant to exist: the
    # auditor discloses one settled invoice -- an amount in the foreign currency
    # and what it actually settled at in dollars -- and that pair *implies* the
    # rate for the period. The disclosed invoice is generally not the ledger row
    # itself, so substituting its dollar figure for the row's amount would be
    # wrong; the rate is what carries over.
    for settlement in adjustments.get("fx_settlements") or []:
        usd, foreign = settlement.get("usd_amount"), settlement.get("foreign_amount")
        currency = (settlement.get("foreign_currency") or "").strip().upper()
        if usd is None:
            continue

        if foreign:
            rate = abs(float(usd)) / abs(float(foreign))
            targets = [
                t
                for t in transactions
                if t.currency not in ("", "USD")
                and (not currency or t.currency == currency)
                and t.amount is not None
            ]
            note = f"rate {rate:.6f} implied by ${abs(float(usd)):,.2f} / {abs(float(foreign)):,.2f} {currency or 'FX'}"
        else:
            # Only one figure disclosed: it is the row's own settled amount.
            match = _match_transaction(
                transactions, settlement.get("txn_id"), settlement.get("counterparty")
            )
            targets, rate, note = ([match] if match else []), None, "settled amount disclosed"

        for target in targets:
            sign = -1.0 if (target.amount or 0) < 0 else 1.0
            converted = (
                abs(target.amount) * rate if rate is not None else abs(float(usd))
            )
            transactions[transactions.index(target)] = replace(
                target, amount=sign * converted, currency="USD"
            )
            state.notes.append(f"{target.txn_id}: {target.currency}->USD {converted:,.2f} ({note})")

    state.transactions = transactions

    # --- rows the auditor moved out of the covenant period ----------------
    for exclusion in adjustments.get("period_exclusions") or []:
        target = _match_transaction(transactions, exclusion.get("txn_id"))
        if target:
            state.excluded.add(target.txn_id)
            state.notes.append(f"{target.txn_id}: excluded from the covenant period")

    # --- accepted reclassifications only ----------------------------------
    for finding in adjustments.get("reclassifications") or []:
        if not finding.get("applied"):
            subject = finding.get("counterparty") or finding.get("txn_id") or "unidentified item"
            target = finding.get("to_category")
            # Two different things reach this branch: a finding the auditor
            # considered and declined, and one the document merely mentions
            # without reaching a conclusion (typically deferring to the separate
            # agreed-procedures report). Neither is applied, but saying "declined"
            # for the second would misdescribe the document.
            reason = (
                f"not applied - reclassification to {target} was considered and declined"
                if target
                else "not applied - mentioned without a stated conclusion"
            )
            state.notes.append(f"{subject}: {reason}")
            continue
        target = _match_transaction(
            transactions, finding.get("txn_id"), finding.get("counterparty"), finding.get("amount")
        )
        to_category = finding.get("to_category")
        if not target or not to_category:
            continue
        state.reclassified[target.txn_id] = (state.categories.get(target.txn_id, ""), to_category)
        state.categories[target.txn_id] = to_category
        state.notes.append(f"{target.txn_id}: reclassified to {to_category}")

    # --- who counts as a related party / an unrestricted subsidiary --------
    kyc = facts.get("kyc") or {}
    threshold = kyc.get("ownership_threshold_percent")
    if threshold is not None:
        inclusive = (kyc.get("ownership_comparator") or ">=") == ">="
        for holding in kyc.get("ownership") or []:
            percent = holding.get("percent")
            if percent is None:
                continue
            if percent >= threshold if inclusive else percent > threshold:
                state.related_parties.add(normalise_entity(holding.get("name")))

    sub_threshold = kyc.get("subsidiary_threshold_percent")
    if sub_threshold is not None:
        below_is_unrestricted = kyc.get("subsidiary_unrestricted_below", True)
        for sub in kyc.get("subsidiaries") or []:
            percent = sub.get("percent")
            if percent is None:
                continue
            unrestricted = percent < sub_threshold if below_is_unrestricted else percent >= sub_threshold
            if unrestricted:
                state.unrestricted_subsidiaries.add(normalise_entity(sub.get("name")))

    return state


def quantities(state: Adjusted, facts: dict) -> dict[str, float]:
    """Every quantity a covenant formula may reference, for one borrower."""
    rows = state.active()
    values: dict[str, float] = {}

    def outflow(category: str) -> float:
        return sum(
            -t.amount
            for t in rows
            if state.categories.get(t.txn_id) == category and (t.amount or 0) < 0
        )

    def inflow(category: str) -> float:
        return sum(
            t.amount
            for t in rows
            if state.categories.get(t.txn_id) == category and (t.amount or 0) > 0
        )

    adjustments = facts.get("adjustments") or {}

    # Disclosed obligations that were never booked as a transaction.
    disclosed: dict[str, float] = {category: 0.0 for category in EXPENSE_CATEGORIES}
    for item in adjustments.get("off_ledger_obligations") or []:
        category = item.get("category")
        if category in disclosed and item.get("amount") is not None:
            disclosed[category] += abs(float(item["amount"]))
    for category, total in disclosed.items():
        values[disclosed_quantity(category)] = total

    for name, category in EXPENSE_QUANTITIES.items():
        values[name] = outflow(category)
    for name, category in INFLOW_QUANTITIES.items():
        values[name] = inflow(category)

    # Capital assets handed to a subsidiary leave the borrower as capital
    # spending just as a purchase does, so total capital expenditure covers
    # both. Covenants that measure the transfers alone reference them through
    # their own quantity below.
    values["CAPEX"] += values["ASSET_TRANSFERS_TO_SUBSIDIARIES"]

    values["EBITDA"] = values["REVENUE"] - values["OPERATING_EXPENSES"]

    # A one-off item is added back only if it was actually deducted in the first
    # place. The auditor's schedule lists candidates, not conclusions: an item
    # booked outside operating expenses never reduced EBITDA, so adding it back
    # would overstate earnings. Items below the disclosed materiality floor are
    # excluded by the floor itself.
    floor = float(adjustments.get("one_off_materiality_floor") or 0.0)
    addbacks = 0.0
    for item in adjustments.get("one_off_items") or []:
        if item.get("amount") is None:
            continue
        amount = abs(float(item["amount"]))
        if amount < floor:
            continue
        booked = _match_transaction(rows, None, item.get("counterparty"), amount)
        if booked is None or state.categories.get(booked.txn_id) != "operating_expenses":
            continue
        addbacks += amount
    values["EBITDA_ADDBACKS"] = addbacks
    values["ADJUSTED_EBITDA"] = values["EBITDA"] + addbacks

    # A payment counts as related-party on the strength of who was paid, not on
    # how the payment was described -- every agreement in this set says so.
    values["RELATED_PARTY_PAYMENTS"] = sum(
        -t.amount
        for t in rows
        if (t.amount or 0) < 0 and normalise_entity(t.counterparty) in state.related_parties
    )

    values["ASSET_TRANSFERS_TO_UNRESTRICTED_SUBSIDIARIES"] = sum(
        -t.amount
        for t in rows
        if (t.amount or 0) < 0
        and state.categories.get(t.txn_id) == "asset_transfer_to_subsidiary"
        and normalise_entity(t.counterparty) in state.unrestricted_subsidiaries
    )

    # Group figures are set only when the parent's report actually supplied
    # them. Leaving them absent (rather than zero) makes any formula that needs
    # one fail in the evaluator, which flags the cell -- a missing group report
    # must not quietly become "the Group spent nothing".
    group = facts.get("group") or {}
    for name, key in (
        ("GROUP_CAPEX", "group_capex"),
        ("GROUP_TOTAL_DEBT", "group_total_debt"),
        ("GROUP_EBITDA", "group_ebitda"),
    ):
        value = group.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values[name] = float(value)

    for quarter in (1, 2, 3, 4):
        values[f"REVENUE_Q{quarter}"] = sum(
            t.amount
            for t in rows
            if state.categories.get(t.txn_id) == "revenue"
            and (t.amount or 0) > 0
            and _quarter(t.date) == quarter
        )

    # Ledger-derived quantities default to zero because an empty category really
    # is zero. Document-sourced ones deliberately do not (see above).
    for name in DERIVED_QUANTITIES:
        if name not in DOCUMENT_SOURCED_QUANTITIES:
            values.setdefault(name, 0.0)
    return values


def _quarter(date: str) -> int:
    try:
        return (int(date.split("-")[1]) - 1) // 3 + 1
    except (IndexError, ValueError):
        return 0


def evaluate_covenant(spec: dict, values: dict[str, float]) -> tuple[float | None, str | None, str]:
    """Return (actual, status, explanation) for one clause."""
    metric = str(spec.get("metric") or "").strip()
    try:
        actual = abs(evaluate(metric, values))
    except FormulaError as exc:
        return None, None, f"could not evaluate {metric!r}: {exc}"

    direction = (spec.get("direction") or "max").lower()
    threshold = spec.get("threshold")

    # A springing covenant is only tested when its trigger is met; until then
    # the borrower complies whatever the metric reads, and the metric is still
    # what gets reported.
    gate = spec.get("applies_if")
    if gate:
        try:
            gate_value = evaluate(str(gate), values)
        except FormulaError as exc:
            return actual, None, f"could not evaluate condition {gate!r}: {exc}"
        if not _compare(gate_value, spec.get("applies_if_operator"), spec.get("applies_if_value")):
            return actual, "COMPLIANT", (
                f"condition {gate} {spec.get('applies_if_operator')} "
                f"{spec.get('applies_if_value')} not met ({gate_value:,.2f}) - clause does not apply"
            )

    if threshold is None:
        return actual, None, "no threshold parsed"

    threshold = float(threshold)
    breached = actual > threshold if direction == "max" else actual < threshold
    status = "BREACH" if breached else "COMPLIANT"
    return actual, status, f"{actual:,.4f} vs {direction} {threshold:,.2f}"


def _compare(value: float, operator: str | None, target) -> bool:
    if target is None or operator is None:
        return True
    target = float(target)
    return {
        ">": value > target,
        ">=": value >= target,
        "<": value < target,
        "<=": value <= target,
    }.get(operator, True)
