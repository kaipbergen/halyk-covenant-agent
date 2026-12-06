"""Choosing ``evidence_txn_id`` by counterfactual, not by size.

The rules are explicit that the evidence transaction is the one whose
reclassification, inclusion, exclusion or correction *determines* the verdict --
"remove it and the verdict changes" -- and equally explicit that the largest
line in the category, the last one before period close, and whichever row
happened to tip a running total are all *not* evidence.

So the test here is literally the counterfactual: take each disclosed adjustment
in turn, undo just that one, recompute the covenant, and see whether the status
flips. An adjustment that flips it is the answer; if none does, the cell is
aggregate in nature and the field stays null, which is what the key holds for
ratio and aggregate tests.
"""

from __future__ import annotations

import copy
import re

from .compute import (
    Adjusted,
    apply_adjustments,
    evaluate_covenant,
    normalise_entity,
    quantities,
)


def _facts_without(facts: dict, kind: str, index: int) -> dict:
    trimmed = copy.deepcopy(facts)
    items = (trimmed.get("adjustments") or {}).get(kind) or []
    if 0 <= index < len(items):
        items.pop(index)
    return trimmed


def find_evidence(
    scenario_id: str,
    spec: dict,
    facts: dict,
    categories: dict[str, str],
    state: Adjusted,
    status: str | None,
) -> tuple[str | None, str]:
    """The single adjustment whose removal flips this covenant's verdict."""
    if status is None:
        return None, "no status computed"

    adjustments = facts.get("adjustments") or {}
    # Only adjustments that attach to a specific transaction can be evidence;
    # an off-ledger disclosure has no txn_id to report.
    kinds = ("reclassifications", "period_exclusions", "amount_corrections", "fx_settlements")

    for kind in kinds:
        for index, item in enumerate(adjustments.get(kind) or []):
            if kind == "reclassifications" and not item.get("applied"):
                continue  # a declined finding changes nothing, so it decides nothing
            counterfactual = _facts_without(facts, kind, index)
            trial_state = apply_adjustments(scenario_id, counterfactual, categories)
            trial_actual, trial_status, _ = evaluate_covenant(
                spec, quantities(trial_state, counterfactual)
            )
            if trial_status is not None and trial_status != status:
                txn_id = _resolve_txn_id(item, state, trial_state)
                if txn_id:
                    return txn_id, (
                        f"removing the {kind[:-1]} on {txn_id} flips the verdict to {trial_status}"
                    )

    return _decisive_transaction(spec, facts, state, status)


def _decisive_transaction(
    spec: dict, facts: dict, state: Adjusted, status: str
) -> tuple[str | None, str]:
    """The one booked transaction whose inclusion decides the verdict, if any.

    The rules count inclusion alongside reclassification and correction, but
    they also rule out the transaction that merely tipped a running total. The
    uniqueness check is what separates the two: if removing any one of several
    rows would flip the verdict, then no single row decides it -- that is an
    aggregate limit, and the field belongs empty. Only when exactly one
    transaction in the whole ledger has that power is it the determining one.
    """
    candidates = _document_touched(state)
    flippers: list[str] = []
    for txn in [t for t in state.active() if t.txn_id in candidates]:
        trial = copy.copy(state)
        trial.excluded = set(state.excluded) | {txn.txn_id}
        _, trial_status, _ = evaluate_covenant(spec, quantities(trial, facts))
        if trial_status is not None and trial_status != status:
            flippers.append(txn.txn_id)
            if len(flippers) > 1:
                return None, "several transactions would each flip the verdict - aggregate test"

    if len(flippers) == 1:
        return flippers[0], f"{flippers[0]} alone determines the verdict; without it it flips"
    return None, "no single transaction changes the verdict - aggregate test"


def _document_touched(state: Adjusted) -> set[str]:
    """Transactions a document says something specific about.

    Evidence is meant to be the transaction whose reclassification, inclusion,
    exclusion or correction drives the verdict -- in every case, something a
    document *did* to that row. A row that merely sits in the measured category
    because of how its description reads has not been singled out by anyone, and
    a category total resting on one such row is still an aggregate test.

    A related-party payment counts as singled out: it enters the measurement
    because the KYC dossier names its counterparty, not because of how the
    payment was described -- which is exactly what the agreements say.
    """
    # A declined (or inconclusive) reclassification's note names its subject
    # transaction too -- e.g. "TXN-...: not applied - reclassification to X
    # was considered and declined" -- but nothing was actually done to that
    # row, so it must not count as touched just because the regex scan below
    # would otherwise match its id.
    touched = set(state.reclassified) | set(state.excluded)
    acted_notes = " ".join(n for n in state.notes if "not applied" not in n)
    touched.update(re.findall(r"TXN-[A-Za-z0-9]+-\d+", acted_notes))
    for txn in state.transactions:
        counterparty = normalise_entity(txn.counterparty)
        if counterparty in state.related_parties or counterparty in state.unrestricted_subsidiaries:
            touched.add(txn.txn_id)
    return touched


def _resolve_txn_id(item: dict, state: Adjusted, trial_state: Adjusted) -> str | None:
    """The transaction an adjustment refers to, including when it was matched by name."""
    if item.get("txn_id"):
        return item["txn_id"]
    # Reclassifications are often stated by counterparty and amount; the applied
    # state already resolved them to a row, so diff the two classifications.
    changed = [
        txn_id
        for txn_id, category in state.categories.items()
        if trial_state.categories.get(txn_id) != category
    ]
    if len(changed) == 1:
        return changed[0]
    moved = state.excluded ^ trial_state.excluded
    return moved.pop() if len(moved) == 1 else None
