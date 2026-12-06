"""Shared fixtures for tests that exercise the compute/evidence pipeline.

``apply_adjustments`` and ``quantities`` read transactions through
``ledger.transactions_for``, which in production loads the real CSV named in
``covenant_agent.config``. Tests have no business touching that file, so
``ledger`` is monkeypatched here to serve an in-memory list instead.
"""

from __future__ import annotations

import pytest

from covenant_agent.ledger import Transaction


def make_txn(
    txn_id: str,
    amount: float | None,
    *,
    category: str | None = None,
    counterparty: str = "Acme Supplies LLP",
    date: str = "2025-03-15",
    currency: str = "USD",
    scenario_id: str = "P1",
    account_id: str = "ACC-7801",
    description: str = "",
) -> Transaction:
    return Transaction(
        txn_id=txn_id,
        scenario_id=scenario_id,
        date=date,
        account_id=account_id,
        counterparty=counterparty,
        description=description,
        amount=amount,
        currency=currency,
    ), category


@pytest.fixture
def ledger_of(monkeypatch):
    """Install a fixed set of (Transaction, category) pairs as the scenario's ledger.

    Returns a function: ``ledger_of(*txn_category_pairs)`` -> categories dict,
    after patching ``transactions_for`` in both modules that imported it by
    name so callers only need one fixture regardless of which module they call.
    """

    def _install(*pairs: tuple[Transaction, str | None]) -> dict[str, str]:
        transactions = [txn for txn, _ in pairs]
        categories = {txn.txn_id: cat for txn, cat in pairs if cat is not None}

        def _transactions_for(scenario_id: str) -> list[Transaction]:
            return [t for t in transactions if t.scenario_id == scenario_id]

        monkeypatch.setattr("covenant_agent.compute.transactions_for", _transactions_for)
        return categories

    return _install
