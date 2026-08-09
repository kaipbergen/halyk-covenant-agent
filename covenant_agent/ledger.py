"""The transaction ledger: loading, scoping, and the account/scenario bridge.

The ledger is one flat table covering every account the bank holds, with no
category column and no scenario column. Two conventions make it navigable:
``txn_id`` is ``TXN-{scenario_id}-####``, and each scenario occupies exactly one
``account_id``. That correspondence is the only place where the identifier space
used by the documents (accounts) meets the one used by the submission template
(scenarios), so it is derived here from the data rather than configured.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache

from .config import LEDGER_CSV

# ``TXN-{scenario}-...``. Everything after the scenario segment is an internal
# sequence whose shape is not fixed: most borrowers use a plain number
# (``TXN-P4-0007``) but some interpose a category segment
# (``TXN-KC-CAP-29``). Only the segment immediately after ``TXN-`` identifies
# the borrower, so that is all this matches -- requiring a numeric tail silently
# dropped every row of one borrower, leaving it with no transactions at all and
# no error to show for it.
TXN_ID_RE = re.compile(r"^TXN-([A-Za-z0-9]+)-.+$")


@dataclass(frozen=True)
class Transaction:
    txn_id: str
    scenario_id: str
    date: str
    account_id: str
    counterparty: str
    description: str
    # Signed as booked: expenses negative, receipts positive. ``None`` where the
    # accounting dump omitted the figure -- those rows are real transactions
    # whose amount is disclosed only in the auditor's or treasury's notes, and
    # dropping them understates the metric rather than erroring.
    amount: float | None
    currency: str

    @property
    def is_expense(self) -> bool:
        return self.amount is not None and self.amount < 0


@lru_cache(maxsize=1)
def load_ledger() -> tuple[Transaction, ...]:
    rows: list[Transaction] = []
    with open(LEDGER_CSV, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            match = TXN_ID_RE.match(row["txn_id"])
            if not match:
                continue
            rows.append(
                Transaction(
                    txn_id=row["txn_id"],
                    scenario_id=match.group(1),
                    date=row["date"],
                    account_id=row["account_id"],
                    counterparty=row["counterparty"],
                    description=row["description"],
                    amount=float(row["amount"]) if row["amount"].strip() else None,
                    currency=row["currency"].strip().upper(),
                )
            )
    return tuple(rows)


@lru_cache(maxsize=1)
def account_to_scenario() -> dict[str, str]:
    """Map each ``account_id`` to its ``scenario_id`` using the ledger's own pairing.

    Only unambiguous 1:1 pairs are returned; an account that appears under two
    scenario prefixes would make every document linked through it unsafe.
    """
    seen: dict[str, set[str]] = {}
    for txn in load_ledger():
        seen.setdefault(txn.account_id, set()).add(txn.scenario_id)
    return {acc: next(iter(s)) for acc, s in seen.items() if len(s) == 1}


def transactions_for(scenario_id: str) -> list[Transaction]:
    return [t for t in load_ledger() if t.scenario_id == scenario_id]
