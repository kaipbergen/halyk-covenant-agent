"""Tests for the adjustment and aggregation logic in ``covenant_agent.compute``.

These exercise the exact mechanics the project's recon notes call out as the
dataset's traps: sign-based reversal exclusion, declined-vs-accepted
reclassifications, the EBITDA add-back's "was it actually deducted" check, and
FX conversion by implied rate rather than by substituting the disclosed
figure. A regression in any of these silently produces a wrong ``actual``
with no exception raised, which is exactly the failure mode this project is
built to avoid.
"""

from __future__ import annotations

import pytest

from covenant_agent.compute import apply_adjustments, evaluate_covenant, quantities
from tests.conftest import make_txn


class TestQuantityAggregation:
    def test_expenses_sum_only_negative_rows(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", -1000.0, category="operating_expenses"),
            make_txn("TXN-P1-0002", -500.0, category="operating_expenses"),
        )
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert values["OPERATING_EXPENSES"] == 1500.0

    def test_refund_does_not_net_against_expense(self, ledger_of):
        # A positive "refund" row in the same category must not reduce the
        # expense total -- only negative rows are summed as outflow.
        pairs = (
            make_txn("TXN-P1-0001", -1000.0, category="operating_expenses"),
            make_txn("TXN-P1-0002", 400.0, category="operating_expenses", description="refund"),
        )
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert values["OPERATING_EXPENSES"] == 1000.0

    def test_revenue_excludes_negative_rows(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 5000.0, category="revenue"),
            make_txn("TXN-P1-0002", -200.0, category="revenue", description="chargeback"),
        )
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert values["REVENUE"] == 5000.0

    def test_capex_includes_transfers_to_subsidiary(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", -1000.0, category="capital_expenditure"),
            make_txn("TXN-P1-0002", -300.0, category="asset_transfer_to_subsidiary"),
        )
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert values["CAPEX"] == 1300.0
        assert values["ASSET_TRANSFERS_TO_SUBSIDIARIES"] == 300.0

    def test_ebitda_is_revenue_minus_operating_expenses(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn("TXN-P1-0002", -400.0, category="operating_expenses"),
        )
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert values["EBITDA"] == 600.0

    def test_group_quantities_absent_when_not_disclosed(self, ledger_of):
        categories = ledger_of(*(make_txn("TXN-P1-0001", -1.0, category="operating_expenses"),))
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert "GROUP_CAPEX" not in values

    def test_group_quantities_present_when_disclosed(self, ledger_of):
        categories = ledger_of(*(make_txn("TXN-P1-0001", -1.0, category="operating_expenses"),))
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {"group": {"group_capex": 12345.0}})
        assert values["GROUP_CAPEX"] == 12345.0

    def test_a_boolean_group_figure_is_treated_as_absent_not_coerced_to_1_or_0(self, ledger_of):
        # bool is a subclass of int, so a malformed-but-JSON-valid True/False
        # group figure must not silently become 1.0/0.0 -- same bug class as
        # formula.py's and pipeline.py's threshold coercion (DEVLOG 2026-12-16).
        categories = ledger_of(*(make_txn("TXN-P1-0001", -1.0, category="operating_expenses"),))
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {"group": {"group_capex": True}})
        assert "GROUP_CAPEX" not in values

    def test_disclosed_off_ledger_obligation(self, ledger_of):
        categories = ledger_of(*(make_txn("TXN-P1-0001", -1.0, category="taxes"),))
        facts = {"adjustments": {"off_ledger_obligations": [{"category": "taxes", "amount": 777.0}]}}
        state = apply_adjustments("P1", facts, categories)
        values = quantities(state, facts)
        assert values["DISCLOSED_TAXES"] == 777.0


class TestEbitdaAddbacks:
    def _state_and_facts(self, ledger_of, one_off_items, floor=0.0):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue"),
            make_txn(
                "TXN-P1-0002",
                -481247.63,
                category="operating_expenses",
                counterparty="Flood Remediation Contractors",
            ),
            make_txn(
                "TXN-P1-0003",
                -342905.28,
                category="professional_fees",
                counterparty="Arbitration Chambers LLP",
            ),
        )
        categories = ledger_of(*pairs)
        facts = {"adjustments": {"one_off_items": one_off_items, "one_off_materiality_floor": floor}}
        state = apply_adjustments("P1", facts, categories)
        return state, facts

    def test_addback_applies_when_booked_in_operating_expenses(self, ledger_of):
        items = [{"counterparty": "Flood Remediation Contractors", "amount": 481247.63}]
        state, facts = self._state_and_facts(ledger_of, items)
        values = quantities(state, facts)
        assert values["EBITDA_ADDBACKS"] == pytest.approx(481247.63)

    def test_addback_skipped_when_booked_outside_operating_expenses(self, ledger_of):
        # Booked as professional fees, so it never reduced EBITDA in the first
        # place -- adding it back would overstate earnings.
        items = [{"counterparty": "Arbitration Chambers LLP", "amount": 342905.28}]
        state, facts = self._state_and_facts(ledger_of, items)
        values = quantities(state, facts)
        assert values["EBITDA_ADDBACKS"] == 0.0

    def test_addback_skipped_below_materiality_floor(self, ledger_of):
        items = [{"counterparty": "Flood Remediation Contractors", "amount": 481247.63}]
        state, facts = self._state_and_facts(ledger_of, items, floor=500000.0)
        values = quantities(state, facts)
        assert values["EBITDA_ADDBACKS"] == 0.0


class TestReclassification:
    def test_accepted_reclassification_moves_the_category(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", -500.0, category="consulting"),)
        categories = ledger_of(*pairs)
        facts = {
            "adjustments": {
                "reclassifications": [
                    {"txn_id": "TXN-P1-0001", "applied": True, "to_category": "interest_expense"}
                ]
            }
        }
        state = apply_adjustments("P1", facts, categories)
        assert state.categories["TXN-P1-0001"] == "interest_expense"
        values = quantities(state, facts)
        assert values["INTEREST_EXPENSE"] == 500.0

    def test_declined_reclassification_is_not_applied(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", -500.0, category="operating_expenses"),)
        categories = ledger_of(*pairs)
        facts = {
            "adjustments": {
                "reclassifications": [
                    {
                        "txn_id": "TXN-P1-0001",
                        "applied": False,
                        "to_category": "insurance_premiums",
                    }
                ]
            }
        }
        state = apply_adjustments("P1", facts, categories)
        assert state.categories["TXN-P1-0001"] == "operating_expenses"
        assert "considered and declined" in state.notes[0]


class TestAmountCorrections:
    def test_blank_amount_defaults_to_an_expense(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", None, category="taxes"),)
        categories = ledger_of(*pairs)
        facts = {"adjustments": {"amount_corrections": [{"txn_id": "TXN-P1-0001", "amount": 486204.19}]}}
        state = apply_adjustments("P1", facts, categories)
        values = quantities(state, facts)
        assert values["TAXES"] == pytest.approx(486204.19)

    def test_explicit_is_expense_false_treated_as_inflow(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", None, category="revenue"),)
        categories = ledger_of(*pairs)
        facts = {
            "adjustments": {
                "amount_corrections": [
                    {"txn_id": "TXN-P1-0001", "amount": 1000.0, "is_expense": False}
                ]
            }
        }
        state = apply_adjustments("P1", facts, categories)
        values = quantities(state, facts)
        assert values["REVENUE"] == 1000.0


class TestFxConversion:
    def test_rate_is_implied_not_substituted(self, ledger_of):
        # The disclosed invoice (100 EUR -> $116) is smaller than the actual
        # ledger row (1000 EUR); only the *rate* carries over, the disclosed
        # dollar figure must not replace the row's own amount.
        pairs = (
            make_txn("TXN-P1-0001", -1000.0, category="operating_expenses", currency="EUR"),
        )
        categories = ledger_of(*pairs)
        facts = {
            "adjustments": {
                "fx_settlements": [
                    {"usd_amount": 116.0, "foreign_amount": 100.0, "foreign_currency": "EUR"}
                ]
            }
        }
        state = apply_adjustments("P1", facts, categories)
        values = quantities(state, facts)
        assert values["OPERATING_EXPENSES"] == pytest.approx(1160.0)

    def test_settled_amount_only_sets_the_row_directly(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", -1.0, category="operating_expenses", currency="EUR"),
        )
        categories = ledger_of(*pairs)
        facts = {
            "adjustments": {"fx_settlements": [{"txn_id": "TXN-P1-0001", "usd_amount": 83690.23}]}
        }
        state = apply_adjustments("P1", facts, categories)
        values = quantities(state, facts)
        assert values["OPERATING_EXPENSES"] == pytest.approx(83690.23)


class TestPeriodExclusion:
    def test_excluded_transaction_is_dropped_from_totals(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", -1000.0, category="operating_expenses"),
            make_txn("TXN-P1-0002", -500.0, category="operating_expenses"),
        )
        categories = ledger_of(*pairs)
        facts = {"adjustments": {"period_exclusions": [{"txn_id": "TXN-P1-0002"}]}}
        state = apply_adjustments("P1", facts, categories)
        values = quantities(state, facts)
        assert values["OPERATING_EXPENSES"] == 1000.0
        assert "TXN-P1-0002" in state.excluded


class TestRelatedPartyThreshold:
    def test_inclusive_comparator_includes_the_boundary(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", -100.0, category="professional_fees", counterparty="Aral Capital"),)
        categories = ledger_of(*pairs)
        facts = {
            "kyc": {
                "ownership_threshold_percent": 30.0,
                "ownership_comparator": ">=",
                "ownership": [{"name": "Aral Capital", "percent": 30.0}],
            }
        }
        state = apply_adjustments("P1", facts, categories)
        assert "aral capital" in state.related_parties

    def test_exclusive_comparator_excludes_the_boundary(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", -100.0, category="professional_fees", counterparty="Aral Capital"),)
        categories = ledger_of(*pairs)
        facts = {
            "kyc": {
                "ownership_threshold_percent": 30.0,
                "ownership_comparator": ">",
                "ownership": [{"name": "Aral Capital", "percent": 30.0}],
            }
        }
        state = apply_adjustments("P1", facts, categories)
        assert "aral capital" not in state.related_parties


class TestUnrestrictedSubsidiaries:
    """P9's 6.1 needs exactly this quantity: transfers to unrestricted subs /
    total CapEx (DEVLOG finding 14a). The subsidiary threshold and its
    direction (``subsidiary_unrestricted_below``) had no coverage at all, so a
    sign flip here would silently swap numerator terms with no test to catch
    it.
    """

    def test_below_threshold_subsidiary_is_unrestricted_by_default(self, ledger_of):
        pairs = (
            make_txn(
                "TXN-P1-0001",
                -418204.37,
                category="asset_transfer_to_subsidiary",
                counterparty="Minor Logistics Sub",
            ),
        )
        categories = ledger_of(*pairs)
        facts = {
            "kyc": {
                "subsidiary_threshold_percent": 50.0,
                "subsidiaries": [{"name": "Minor Logistics Sub", "percent": 20.0}],
            }
        }
        state = apply_adjustments("P1", facts, categories)
        assert "minor logistics sub" in state.unrestricted_subsidiaries

    def test_at_or_above_threshold_subsidiary_is_restricted_by_default(self, ledger_of):
        pairs = (
            make_txn(
                "TXN-P1-0001",
                -418204.37,
                category="asset_transfer_to_subsidiary",
                counterparty="Core Operating Sub",
            ),
        )
        categories = ledger_of(*pairs)
        facts = {
            "kyc": {
                "subsidiary_threshold_percent": 50.0,
                "subsidiaries": [{"name": "Core Operating Sub", "percent": 50.0}],
            }
        }
        state = apply_adjustments("P1", facts, categories)
        assert "core operating sub" not in state.unrestricted_subsidiaries

    def test_direction_can_be_inverted_to_above_is_unrestricted(self, ledger_of):
        pairs = (
            make_txn(
                "TXN-P1-0001",
                -418204.37,
                category="asset_transfer_to_subsidiary",
                counterparty="Majority Owned Sub",
            ),
        )
        categories = ledger_of(*pairs)
        facts = {
            "kyc": {
                "subsidiary_threshold_percent": 50.0,
                "subsidiary_unrestricted_below": False,
                "subsidiaries": [{"name": "Majority Owned Sub", "percent": 80.0}],
            }
        }
        state = apply_adjustments("P1", facts, categories)
        assert "majority owned sub" in state.unrestricted_subsidiaries

    def test_only_unrestricted_transfers_count_toward_the_quantity(self, ledger_of):
        pairs = (
            make_txn(
                "TXN-P1-0001",
                -418204.37,
                category="asset_transfer_to_subsidiary",
                counterparty="Minor Logistics Sub",
            ),
            make_txn(
                "TXN-P1-0002",
                -720323.01,
                category="asset_transfer_to_subsidiary",
                counterparty="Core Operating Sub",
            ),
        )
        categories = ledger_of(*pairs)
        facts = {
            "kyc": {
                "subsidiary_threshold_percent": 50.0,
                "subsidiaries": [
                    {"name": "Minor Logistics Sub", "percent": 20.0},
                    {"name": "Core Operating Sub", "percent": 50.0},
                ],
            }
        }
        state = apply_adjustments("P1", facts, categories)
        values = quantities(state, facts)
        assert values["ASSET_TRANSFERS_TO_UNRESTRICTED_SUBSIDIARIES"] == 418204.37
        assert values["CAPEX"] == 418204.37 + 720323.01


class TestQuarterlyRevenue:
    def test_revenue_bucketed_by_transaction_quarter(self, ledger_of):
        pairs = (
            make_txn("TXN-P1-0001", 1000.0, category="revenue", date="2025-02-10"),  # Q1
            make_txn("TXN-P1-0002", 2000.0, category="revenue", date="2025-05-20"),  # Q2
            make_txn("TXN-P1-0003", 3000.0, category="revenue", date="2025-08-01"),  # Q3
            make_txn("TXN-P1-0004", 4000.0, category="revenue", date="2025-11-30"),  # Q4
        )
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert values["REVENUE_Q1"] == 1000.0
        assert values["REVENUE_Q2"] == 2000.0
        assert values["REVENUE_Q3"] == 3000.0
        assert values["REVENUE_Q4"] == 4000.0

    def test_malformed_date_falls_into_no_quarter_rather_than_raising(self, ledger_of):
        pairs = (make_txn("TXN-P1-0001", 1000.0, category="revenue", date="not-a-date"),)
        categories = ledger_of(*pairs)
        state = apply_adjustments("P1", {}, categories)
        values = quantities(state, {})
        assert values["REVENUE_Q1"] == 0.0
        assert values["REVENUE_Q2"] == 0.0
        assert values["REVENUE_Q3"] == 0.0
        assert values["REVENUE_Q4"] == 0.0


class TestEvaluateCovenant:
    def test_max_direction_breach(self):
        spec = {"metric": "A / B", "direction": "max", "threshold": 1.5}
        actual, status, _ = evaluate_covenant(spec, {"A": 4.0, "B": 2.0})
        assert actual == 2.0
        assert status == "BREACH"

    def test_min_direction_compliant(self):
        spec = {"metric": "A / B", "direction": "min", "threshold": 1.0}
        actual, status, _ = evaluate_covenant(spec, {"A": 4.0, "B": 2.0})
        assert actual == 2.0
        assert status == "COMPLIANT"

    def test_no_threshold_leaves_status_none(self):
        spec = {"metric": "A"}
        actual, status, _ = evaluate_covenant(spec, {"A": 5.0})
        assert actual == 5.0
        assert status is None

    def test_unevaluable_metric_returns_none_actual(self):
        spec = {"metric": "A / B", "direction": "max", "threshold": 1.0}
        actual, status, explanation = evaluate_covenant(spec, {"A": 4.0})
        assert actual is None
        assert status is None
        assert "unknown quantities" in explanation

    def test_springing_covenant_not_triggered_is_compliant(self):
        spec = {
            "metric": "DEBT / EBITDA",
            "direction": "max",
            "threshold": 0.1,  # would breach if tested
            "applies_if": "REVENUE",
            "applies_if_operator": ">",
            "applies_if_value": 1000.0,
        }
        actual, status, explanation = evaluate_covenant(
            spec, {"DEBT": 100.0, "EBITDA": 1.0, "REVENUE": 500.0}
        )
        assert status == "COMPLIANT"
        assert "does not apply" in explanation

    def test_springing_covenant_triggered_is_tested_normally(self):
        spec = {
            "metric": "DEBT / EBITDA",
            "direction": "max",
            "threshold": 0.1,
            "applies_if": "REVENUE",
            "applies_if_operator": ">",
            "applies_if_value": 1000.0,
        }
        actual, status, _ = evaluate_covenant(
            spec, {"DEBT": 100.0, "EBITDA": 1.0, "REVENUE": 5000.0}
        )
        assert status == "BREACH"
