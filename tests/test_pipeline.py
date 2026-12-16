"""Tests for pipeline.py's pure fallback-cell logic.

``_best_effort_cell`` is what a cell gets when ``evaluate_covenant`` could not
produce a verdict -- the module docstring is explicit that a filled guess
beats a null cell under the contest's own scoring rule. It is pure (no model
call, no ledger), and had no test file at all; `pipeline.py` was the one
module in the compute/decision path this project's test suite had not yet
reached.
"""

from __future__ import annotations

from covenant_agent.pipeline import _best_effort_cell


class TestBestEffortCell:
    def test_status_is_always_compliant_and_evidence_is_always_null(self):
        cell = _best_effort_cell({}, 10.0)
        assert cell["status"] == "COMPLIANT"
        assert cell["evidence_txn_id"] is None

    def test_a_computed_actual_is_kept_rounded_to_two_decimals(self):
        cell = _best_effort_cell({}, 123.456)
        assert cell["actual"] == 123.46

    def test_a_computed_negative_actual_is_reported_as_its_magnitude(self):
        cell = _best_effort_cell({}, -123.456)
        assert cell["actual"] == 123.46

    def test_missing_actual_falls_back_to_the_covenant_threshold(self):
        cell = _best_effort_cell({"threshold": 0.42}, None)
        assert cell["actual"] == 0.42

    def test_missing_actual_with_a_negative_threshold_uses_its_magnitude(self):
        cell = _best_effort_cell({"threshold": -5}, None)
        assert cell["actual"] == 5.0

    def test_missing_actual_with_no_threshold_defaults_to_zero(self):
        cell = _best_effort_cell({}, None)
        assert cell["actual"] == 0.0

    def test_missing_actual_with_a_non_numeric_threshold_defaults_to_zero(self):
        cell = _best_effort_cell({"threshold": "N/A"}, None)
        assert cell["actual"] == 0.0

    def test_missing_actual_with_a_boolean_threshold_defaults_to_zero(self):
        # bool is a subclass of int in Python, so a stray True/False threshold
        # (a malformed-but-JSON-valid model reply) must not be silently
        # coerced to 1.0/0.0 as a *number* -- the same trap formula.py's
        # literal/quantity checks and validate_submission.py's actual check
        # already guard against (see DEVLOG 2026-12-06).
        cell = _best_effort_cell({"threshold": True}, None)
        assert cell["actual"] == 0.0
