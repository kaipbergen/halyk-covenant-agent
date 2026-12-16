"""Tests for classification.py's pure pre/post-processing around the model call.

``_classify_batch`` is the part of this module most worth pinning down: it
decides, from the model's raw per-batch JSON, which categories to trust, when
to retry, and what happens to a transaction the model never returns a
category for (DEVLOG 2026-12-11's "ideas for next time" flagged this module
and extraction.py as the two remaining ones with no dedicated test file).

A stub client fakes just the ``.chat(messages, max_tokens, use_cache=...)``
surface these functions call -- no network, no cache directory.
"""

from __future__ import annotations

import json

import pytest

from covenant_agent.classification import (
    _category_menu,
    _classify_batch,
    _render,
    classify_ledger,
)
from covenant_agent.ledger import Transaction
from covenant_agent.metrics import EXPENSE_CATEGORIES, INFLOW_CATEGORIES, OTHER_CATEGORY


def _txn(txn_id, amount, *, scenario_id="P1", description="", counterparty="Acme LLP") -> Transaction:
    return Transaction(
        txn_id=txn_id,
        scenario_id=scenario_id,
        date="2025-03-15",
        account_id="ACC-7801",
        counterparty=counterparty,
        description=description,
        amount=amount,
        currency="USD",
    )


class StubClient:
    """Returns one canned response per call, in order; records call count."""

    def __init__(self, responses: list):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def chat(self, messages, max_tokens, use_cache=True):
        self.calls.append({"max_tokens": max_tokens, "use_cache": use_cache})
        if not self._responses:
            raise AssertionError("StubClient called more times than it has responses for")
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return json.dumps(response) if not isinstance(response, str) else response


class TestCategoryMenu:
    def test_lists_every_expense_and_inflow_category_but_not_other(self):
        menu = _category_menu()
        for name in (*EXPENSE_CATEGORIES, *INFLOW_CATEGORIES):
            assert f"- {name}:" in menu
        assert OTHER_CATEGORY not in menu

    def test_line_count_matches_the_category_count(self):
        menu = _category_menu()
        assert len(menu.splitlines()) == len(EXPENSE_CATEGORIES) + len(INFLOW_CATEGORIES)


class TestRender:
    def test_positive_amount_is_labelled_as_inflow(self):
        rendered = _render([_txn("TXN-P1-0001", 500.0, description="Sale")])
        assert "поступление" in rendered

    def test_negative_amount_is_labelled_as_expense(self):
        rendered = _render([_txn("TXN-P1-0001", -500.0, description="Repair")])
        assert "расход" in rendered

    def test_missing_amount_defaults_to_expense_label(self):
        # amount=None rows exist (DEVLOG #2a): rendering must not crash on
        # the comparison, and treats an unknown amount as the conservative
        # (non-inflow) case rather than raising.
        rendered = _render([_txn("TXN-P7-0033", None, description="Treasury-only amount")])
        assert "расход" in rendered

    def test_each_row_carries_its_counterparty_and_description(self):
        rendered = _render([_txn("TXN-P1-0001", -10.0, counterparty="Bridgeport Tax", description="VAT payment")])
        assert "TXN-P1-0001" in rendered
        assert "Bridgeport Tax" in rendered
        assert "VAT payment" in rendered


class TestClassifyBatch:
    def test_full_coverage_on_first_attempt_stops_retrying(self):
        batch = [_txn("TXN-P1-0001", -10.0), _txn("TXN-P1-0002", 10.0)]
        client = StubClient(
            [
                {
                    "classifications": [
                        {"txn_id": "TXN-P1-0001", "category": "taxes"},
                        {"txn_id": "TXN-P1-0002", "category": "revenue"},
                    ]
                }
            ]
        )

        result = _classify_batch(client, batch)

        assert result == {"TXN-P1-0001": "taxes", "TXN-P1-0002": "revenue"}
        assert len(client.calls) == 1

    def test_partial_first_reply_is_completed_by_a_retry(self):
        batch = [_txn("TXN-P1-0001", -10.0), _txn("TXN-P1-0002", 10.0)]
        client = StubClient(
            [
                {"classifications": [{"txn_id": "TXN-P1-0001", "category": "taxes"}]},
                {"classifications": [{"txn_id": "TXN-P1-0002", "category": "revenue"}]},
            ]
        )

        result = _classify_batch(client, batch)

        assert result == {"TXN-P1-0001": "taxes", "TXN-P1-0002": "revenue"}
        assert len(client.calls) == 2

    def test_unrecognised_category_name_is_discarded(self):
        batch = [_txn("TXN-P1-0001", -10.0)]
        client = StubClient(
            [{"classifications": [{"txn_id": "TXN-P1-0001", "category": "not_a_real_category"}]}] * 3
        )

        result = _classify_batch(client, batch)

        # Discarded on every attempt, so it falls back to "other" rather than
        # being recorded under a category the rest of the pipeline can't see.
        assert result == {"TXN-P1-0001": OTHER_CATEGORY}

    def test_txn_id_outside_the_batch_is_ignored(self):
        batch = [_txn("TXN-P1-0001", -10.0)]
        client = StubClient(
            [
                {
                    "classifications": [
                        {"txn_id": "TXN-P1-0001", "category": "taxes"},
                        {"txn_id": "TXN-P1-9999", "category": "revenue"},
                    ]
                }
            ]
        )

        result = _classify_batch(client, batch)

        assert result == {"TXN-P1-0001": "taxes"}

    def test_unparseable_reply_on_every_attempt_falls_back_to_other(self):
        batch = [_txn("TXN-P1-0001", -10.0)]
        client = StubClient(["not json at all {{{"] * 3)

        result = _classify_batch(client, batch)

        assert result == {"TXN-P1-0001": OTHER_CATEGORY}
        assert len(client.calls) == 3

    def test_a_failed_call_is_retried_rather_than_raised(self):
        batch = [_txn("TXN-P1-0001", -10.0)]
        client = StubClient(
            [
                RuntimeError("endpoint timed out"),
                {"classifications": [{"txn_id": "TXN-P1-0001", "category": "taxes"}]},
            ]
        )

        result = _classify_batch(client, batch)

        assert result == {"TXN-P1-0001": "taxes"}

    def test_only_the_first_attempt_uses_the_cache(self):
        batch = [_txn("TXN-P1-0001", -10.0)]
        client = StubClient(["not json"] * 3)

        _classify_batch(client, batch)

        assert [c["use_cache"] for c in client.calls] == [True, False, False]


class TestClassifyLedger:
    def test_filters_to_the_requested_scenarios_and_merges_batches(self, monkeypatch):
        ledger = (
            _txn("TXN-P1-0001", -10.0, scenario_id="P1"),
            _txn("TXN-P2-0001", -10.0, scenario_id="P2"),
        )
        monkeypatch.setattr("covenant_agent.classification.load_ledger", lambda: ledger)
        written = {}
        monkeypatch.setattr(
            "covenant_agent.classification.write_json",
            lambda path, value: written.update(value),
        )
        client = StubClient([{"classifications": [{"txn_id": "TXN-P1-0001", "category": "taxes"}]}])

        result = classify_ledger(["P1"], client=client)

        assert result == {"TXN-P1-0001": "taxes"}
        assert written == {"TXN-P1-0001": "taxes"}

    def test_no_matching_transactions_returns_empty_without_calling_the_model(self, monkeypatch):
        ledger = (_txn("TXN-P2-0001", -10.0, scenario_id="P2"),)
        monkeypatch.setattr("covenant_agent.classification.load_ledger", lambda: ledger)
        monkeypatch.setattr("covenant_agent.classification.write_json", lambda path, value: None)
        client = StubClient([])

        result = classify_ledger(["P1"], client=client)

        assert result == {}
        assert client.calls == []
