"""Tests for the counterfactual evidence_txn_id logic in ``covenant_agent.evidence``.

The rule is literal: the evidence transaction is the one whose removal flips
the verdict, and a category total that several rows could each flip on their
own is an aggregate test with no single evidence row, even if one of those
rows happens to be "document-touched". These tests pin both halves down.
"""

from __future__ import annotations

from covenant_agent.compute import apply_adjustments, evaluate_covenant, quantities
from covenant_agent.evidence import find_evidence
from tests.conftest import make_txn


def _run(ledger_of, pairs, facts, spec):
    """Mirror pipeline.py's call shape: find_evidence takes the *raw*
    pre-adjustment classification dict, not the state's already-reclassified
    one -- it re-runs apply_adjustments itself for each counterfactual."""
    categories = ledger_of(*pairs)
    state = apply_adjustments("P1", facts, categories)
    _, status, _ = evaluate_covenant(spec, quantities(state, facts))
    return categories, state, status


class TestExplicitAdjustmentIsEvidence:
    def test_accepted_reclassification_that_flips_status_is_the_evidence(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn("TXN-P1-0002", -300.0, category="consulting"),
        )
        facts = {
            "adjustments": {
                "reclassifications": [
                    {
                        "txn_id": "TXN-P1-0002",
                        "applied": True,
                        "to_category": "operating_expenses",
                    }
                ]
            }
        }
        # EBITDA = REVENUE - OPERATING_EXPENSES. Reclassified: 1000 - 300 = 700.
        # Without the reclassification: 1000 - 0 = 1000.
        spec = {"metric": "EBITDA", "direction": "min", "threshold": 800.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        assert status == "BREACH"  # 700 < 800
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id == "TXN-P1-0002"
        assert "reclassification" in explanation

    def test_declined_reclassification_cannot_be_evidence(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn("TXN-P1-0002", -300.0, category="operating_expenses"),
        )
        facts = {
            "adjustments": {
                "reclassifications": [
                    {"txn_id": "TXN-P1-0002", "applied": False, "to_category": "insurance_premiums"}
                ]
            }
        }
        spec = {"metric": "EBITDA", "direction": "min", "threshold": 800.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id is None
        assert "aggregate" in explanation


class TestAggregateVsSingleTransaction:
    def test_two_untouched_rows_in_one_category_is_an_aggregate_test(self, ledger_of):
        # Neither row was reclassified, excluded, or flagged related-party, so
        # even though removing either one individually would flip the status,
        # no single transaction has been "singled out" by a document -- this
        # must stay an aggregate test with no evidence_txn_id.
        pairs = (
            make_txn("TXN-P1-0001", -600.0, category="operating_expenses"),
            make_txn("TXN-P1-0002", -600.0, category="operating_expenses"),
        )
        facts = {}
        spec = {"metric": "OPERATING_EXPENSES", "direction": "max", "threshold": 1000.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        assert status == "BREACH"  # 1200 > 1000
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id is None
        assert "aggregate" in explanation

    def test_related_party_payment_is_document_touched_and_decisive(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", -500.0, category="professional_fees", counterparty="Aral Capital"),)
        facts = {
            "kyc": {
                "ownership_threshold_percent": 30.0,
                "ownership": [{"name": "Aral Capital", "percent": 33.4}],
            }
        }
        spec = {"metric": "RELATED_PARTY_PAYMENTS", "direction": "max", "threshold": 100.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        assert status == "BREACH"
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id == "TXN-P1-0001"
        assert "alone determines" in explanation


class TestOtherAdjustmentKindsAsEvidence:
    """find_evidence tries reclassifications, period_exclusions,
    amount_corrections and fx_settlements in turn -- only the first kind had
    a test. These cover the other three, including the txn_id-less
    reclassification that ``_resolve_txn_id`` must resolve by diffing
    categories rather than reading an id straight off the finding.
    """

    def test_period_exclusion_that_flips_status_is_the_evidence(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn("TXN-P1-0002", -300.0, category="operating_expenses"),
        )
        facts = {"adjustments": {"period_exclusions": [{"txn_id": "TXN-P1-0002"}]}}
        # Excluded: EBITDA = 1000 - 0 = 1000 (compliant). Without the
        # exclusion the row counts again: 1000 - 300 = 700 (breach).
        spec = {"metric": "EBITDA", "direction": "min", "threshold": 900.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        assert status == "COMPLIANT"
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id == "TXN-P1-0002"
        assert "period_exclusion" in explanation

    def test_amount_correction_that_flips_status_is_the_evidence(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn("TXN-P1-0002", None, category="operating_expenses"),  # blank in the dump
        )
        facts = {
            "adjustments": {
                "amount_corrections": [{"txn_id": "TXN-P1-0002", "amount": 300.0, "is_expense": True}]
            }
        }
        # Corrected: EBITDA = 1000 - 300 = 700 (breach). Without the
        # correction the row stays amount=None, contributing nothing: 1000
        # (compliant).
        spec = {"metric": "EBITDA", "direction": "min", "threshold": 800.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        assert status == "BREACH"
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id == "TXN-P1-0002"
        assert "amount_correction" in explanation

    def test_fx_settlement_that_flips_status_is_the_evidence(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn("TXN-P1-0002", -300.0, category="operating_expenses", currency="EUR"),
        )
        facts = {"adjustments": {"fx_settlements": [{"txn_id": "TXN-P1-0002", "usd_amount": 500.0}]}}
        # Converted: EBITDA = 1000 - 500 = 500 (breach). Without the
        # settlement the row keeps its raw EUR-denominated magnitude, 300:
        # 1000 - 300 = 700 (compliant).
        spec = {"metric": "EBITDA", "direction": "min", "threshold": 600.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        assert status == "BREACH"
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id == "TXN-P1-0002"
        assert "fx_settlement" in explanation

    def test_reclassification_without_a_txn_id_is_resolved_by_category_diff(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn(
                "TXN-P1-0002", -300.0, category="operating_expenses", counterparty="Vendor X"
            ),
        )
        # Disclosed by counterparty + amount only, as some findings are --
        # _resolve_txn_id has no id to read off and must diff categories
        # against the counterfactual to find which row changed.
        facts = {
            "adjustments": {
                "reclassifications": [
                    {
                        "counterparty": "Vendor X",
                        "amount": 300.0,
                        "applied": True,
                        "to_category": "insurance_premiums",
                    }
                ]
            }
        }
        spec = {"metric": "EBITDA", "direction": "min", "threshold": 900.0}
        categories, state, status = _run(ledger_of, pairs, facts, spec)
        assert status == "COMPLIANT"  # reclassified out of opex: 1000 - 0 = 1000
        txn_id, explanation = find_evidence("P1", spec, facts, categories, state, status)
        assert txn_id == "TXN-P1-0002"


class TestNoStatusComputed:
    def test_none_status_short_circuits(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", -1.0, category="operating_expenses"),)
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        txn_id, explanation = find_evidence("P1", {}, {}, categories, state, None)
        assert txn_id is None
        assert explanation == "no status computed"
