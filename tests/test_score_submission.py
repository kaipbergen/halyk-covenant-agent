"""Tests for the per-cell scoring formula in ``scripts/score_submission.py``.

This script has no tests of its own, per DEVLOG's "ideas for next time": a
regression here would look exactly like a pipeline regression and send
debugging effort at the wrong file. These pin the published rule down with
fixed pred/key pairs and their known expected scores, rather than re-deriving
the formula from the docstring each time it needs checking.
"""

from __future__ import annotations

from scripts.score_submission import score_cell


class TestStatus:
    def test_correct_status_awards_half_point(self):
        r = score_cell({"status": "BREACH", "actual": None, "evidence_txn_id": None}, {"status": "BREACH"})
        assert r["status_pts"] == 0.50

    def test_wrong_status_zeroes_the_whole_cell(self):
        key = {"status": "BREACH", "actual": 100.0, "evidence_txn_id": "TXN-P1-0001"}
        pred = {"status": "COMPLIANT", "actual": 100.0, "evidence_txn_id": "TXN-P1-0001"}
        r = score_cell(pred, key)
        assert r["total"] == 0.0

    def test_invalid_status_value_zeroes_the_whole_cell(self):
        key = {"status": "BREACH", "actual": 100.0, "evidence_txn_id": None}
        pred = {"status": "breach", "actual": 100.0, "evidence_txn_id": None}
        r = score_cell(pred, key)
        assert r["total"] == 0.0

    def test_missing_cell_scores_zero(self):
        r = score_cell(None, {"status": "BREACH", "actual": 1.0, "evidence_txn_id": None})
        assert r["total"] == 0.0


class TestActualDecay:
    def test_exact_match_awards_full_actual_points(self):
        key = {"status": "COMPLIANT", "actual": 200.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": 200.0, "evidence_txn_id": None}
        r = score_cell(pred, key)
        assert r["actual_pts"] == 0.30

    def test_error_at_5_percent_decays_to_zero(self):
        key = {"status": "COMPLIANT", "actual": 200.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": 190.0, "evidence_txn_id": None}  # 5% off
        r = score_cell(pred, key)
        assert r["actual_pts"] == 0.0

    def test_error_at_half_the_tolerance_awards_half_the_points(self):
        key = {"status": "COMPLIANT", "actual": 200.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": 195.0, "evidence_txn_id": None}  # 2.5% off
        r = score_cell(pred, key)
        assert r["actual_pts"] == 0.15

    def test_non_numeric_actual_scores_zero(self):
        key = {"status": "COMPLIANT", "actual": 200.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": "200", "evidence_txn_id": None}
        r = score_cell(pred, key)
        assert r["actual_pts"] == 0.0

    def test_boolean_actual_is_not_treated_as_numeric(self):
        # bool is a subclass of int in Python; a True/False "actual" must not
        # silently score as 1.0/0.0.
        key = {"status": "COMPLIANT", "actual": 1.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": True, "evidence_txn_id": None}
        r = score_cell(pred, key)
        assert r["actual_pts"] == 0.0

    def test_zero_key_actual_uses_absolute_error(self):
        key = {"status": "COMPLIANT", "actual": 0.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": 0.001, "evidence_txn_id": None}
        r = score_cell(pred, key)
        assert r["actual_pts"] > 0.0  # tiny absolute error, nowhere near the 0.05 floor


class TestEvidence:
    def test_matching_evidence_awards_its_points_on_top_of_status_and_actual(self):
        key = {"status": "BREACH", "actual": 50.0, "evidence_txn_id": "TXN-P1-0007"}
        pred = {"status": "BREACH", "actual": 50.0, "evidence_txn_id": "TXN-P1-0007"}
        r = score_cell(pred, key)
        assert r["total"] == 1.0

    def test_wrong_evidence_scores_zero_evidence_points_only(self):
        key = {"status": "BREACH", "actual": 50.0, "evidence_txn_id": "TXN-P1-0007"}
        pred = {"status": "BREACH", "actual": 50.0, "evidence_txn_id": "TXN-P1-0099"}
        r = score_cell(pred, key)
        assert r["evidence_pts"] == 0.0
        assert r["status_pts"] == 0.50
        assert r["actual_pts"] == 0.30

    def test_null_key_evidence_rides_actuals_accuracy_at_full_match(self):
        key = {"status": "COMPLIANT", "actual": 10.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": 10.0, "evidence_txn_id": "TXN-anything"}
        r = score_cell(pred, key)
        assert r["evidence_pts"] == 0.20  # full 0.20 because actual matched exactly
        assert r["total"] == 1.0

    def test_null_key_evidence_decays_with_actuals_error(self):
        key = {"status": "COMPLIANT", "actual": 200.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": 195.0, "evidence_txn_id": None}  # 2.5% off
        r = score_cell(pred, key)
        assert r["evidence_pts"] == 0.10  # same 0.5 fraction as actual_pts

    def test_null_key_evidence_scores_zero_when_actual_is_unusable(self):
        key = {"status": "COMPLIANT", "actual": 200.0, "evidence_txn_id": None}
        pred = {"status": "COMPLIANT", "actual": None, "evidence_txn_id": "TXN-anything"}
        r = score_cell(pred, key)
        assert r["evidence_pts"] == 0.0


class TestPerfectAndWorstCell:
    def test_perfect_cell_scores_exactly_one(self):
        key = {"status": "BREACH", "actual": 123.45, "evidence_txn_id": "TXN-P1-0001"}
        pred = {"status": "BREACH", "actual": 123.45, "evidence_txn_id": "TXN-P1-0001"}
        assert score_cell(pred, key)["total"] == 1.0

    def test_completely_wrong_cell_scores_exactly_zero(self):
        key = {"status": "BREACH", "actual": 123.45, "evidence_txn_id": "TXN-P1-0001"}
        pred = {"status": "COMPLIANT", "actual": 1.0, "evidence_txn_id": "TXN-nope"}
        assert score_cell(pred, key)["total"] == 0.0
