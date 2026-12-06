"""Tests for ``covenant_agent.ledger``'s CSV loading and scenario bridge.

These pin down the two parsing edge cases the recon notes flag as silent
failure modes: a blank ``amount`` cell must become ``None``, never ``0.0`` or
a crash, and the scenario id must come from the txn-id prefix even when the
internal sequence after it is not a plain number.
"""

from __future__ import annotations

import csv

import pytest

from covenant_agent import ledger as ledger_module

_HEADER = ["txn_id", "date", "account_id", "counterparty", "description", "amount", "currency"]


def _write_ledger(tmp_path, rows):
    path = tmp_path / "ledger.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(_HEADER)
        writer.writerows(rows)
    return path


@pytest.fixture
def temp_ledger(tmp_path, monkeypatch):
    def _install(rows):
        path = _write_ledger(tmp_path, rows)
        monkeypatch.setattr(ledger_module, "LEDGER_CSV", path)
        ledger_module.load_ledger.cache_clear()
        ledger_module.account_to_scenario.cache_clear()

    yield _install
    ledger_module.load_ledger.cache_clear()
    ledger_module.account_to_scenario.cache_clear()


class TestBlankAmount:
    def test_blank_amount_parses_as_none_not_zero(self, temp_ledger):
        temp_ledger(
            [["TXN-P7-0033", "2025-02-01", "ACC-7807", "Some Vendor", "desc", "", "USD"]]
        )
        txns = ledger_module.transactions_for("P7")
        assert len(txns) == 1
        assert txns[0].amount is None
        assert txns[0].is_expense is False  # unknown amount is not a known expense


class TestScenarioIdFromTxnPrefix:
    def test_non_numeric_internal_sequence_still_resolves_the_scenario(self, temp_ledger):
        # Some borrowers interpose a category segment after the prefix
        # (``TXN-KC-CAP-29``); only the first segment after ``TXN-`` is the
        # scenario id.
        temp_ledger(
            [["TXN-KC-CAP-29", "2025-02-01", "ACC-9999", "Vendor", "desc", "-100", "USD"]]
        )
        txns = ledger_module.transactions_for("KC")
        assert len(txns) == 1
        assert txns[0].scenario_id == "KC"

    def test_row_with_no_txn_prefix_match_is_dropped_not_crashed(self, temp_ledger):
        temp_ledger(
            [
                ["NOT-A-TXN-ID", "2025-02-01", "ACC-9999", "Vendor", "desc", "-100", "USD"],
                ["TXN-P1-0001", "2025-02-01", "ACC-7801", "Vendor", "desc", "-50", "USD"],
            ]
        )
        txns = ledger_module.load_ledger()
        assert len(txns) == 1
        assert txns[0].txn_id == "TXN-P1-0001"


class TestAccountToScenario:
    def test_unambiguous_pairing_is_returned(self, temp_ledger):
        temp_ledger(
            [
                ["TXN-P1-0001", "2025-02-01", "ACC-7801", "Vendor", "desc", "-50", "USD"],
                ["TXN-P1-0002", "2025-02-02", "ACC-7801", "Vendor", "desc", "-60", "USD"],
            ]
        )
        assert ledger_module.account_to_scenario() == {"ACC-7801": "P1"}

    def test_ambiguous_account_is_excluded(self, temp_ledger):
        # An account id that appears under two different scenario prefixes
        # would make every document linked through it unsafe -- it must be
        # dropped rather than guessed at.
        temp_ledger(
            [
                ["TXN-P1-0001", "2025-02-01", "ACC-9000", "Vendor", "desc", "-50", "USD"],
                ["TXN-P2-0001", "2025-02-02", "ACC-9000", "Vendor", "desc", "-60", "USD"],
            ]
        )
        assert ledger_module.account_to_scenario() == {}
