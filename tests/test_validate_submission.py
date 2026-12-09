"""Tests for scripts/validate_submission.py's shape checks.

CASE.ru.md requires the output to match submission_template.json's keys
exactly -- nothing added, renamed, or removed -- and the scoring rule makes a
shape mistake costlier than almost any logic mistake: a malformed status or a
cell under the wrong key zeroes the whole cell, with no partial credit. These
tests cover the checks this script makes on that contract, independent of
whether any particular value is actually correct.
"""

from __future__ import annotations

from scripts.validate_submission import validate_submission

TEMPLATE = {
    "team": "",
    "contact_email": "",
    "model": "",
    "answers": {
        "P1": {
            "6.1": {"status": None, "actual": None, "evidence_txn_id": None},
            "6.2": {"status": None, "actual": None, "evidence_txn_id": None},
        },
        "B1": {
            "6.1": {"status": None, "actual": None, "evidence_txn_id": None},
        },
    },
}


def _filled(status="BREACH", actual=100.0, evidence_txn_id=None):
    return {"status": status, "actual": actual, "evidence_txn_id": evidence_txn_id}


def _valid_submission():
    return {
        "team": "Aqyl AI",
        "contact_email": "team@example.com",
        "model": "moonshotai/Kimi-K3",
        "answers": {
            "P1": {"6.1": _filled(), "6.2": _filled(status="COMPLIANT")},
            "B1": {"6.1": _filled(evidence_txn_id="TXN-B1-0007")},
        },
    }


class TestWellFormedSubmission:
    def test_no_problems_for_a_well_formed_submission(self):
        assert validate_submission(_valid_submission(), TEMPLATE) == []


class TestTopLevel:
    def test_missing_team_field_is_reported(self):
        sub = _valid_submission()
        del sub["team"]
        problems = validate_submission(sub, TEMPLATE)
        assert any("team" in p for p in problems)

    def test_unexpected_top_level_key_is_reported(self):
        sub = _valid_submission()
        sub["extra_field"] = "oops"
        problems = validate_submission(sub, TEMPLATE)
        assert any("extra_field" in p for p in problems)


class TestScenarioKeys:
    def test_missing_scenario_is_reported(self):
        sub = _valid_submission()
        del sub["answers"]["B1"]
        problems = validate_submission(sub, TEMPLATE)
        assert any("missing scenario 'B1'" in p for p in problems)

    def test_unexpected_scenario_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["S1"] = {"6.1": _filled()}
        problems = validate_submission(sub, TEMPLATE)
        assert any("unexpected scenario 'S1'" in p for p in problems)


class TestCovenantKeys:
    def test_missing_covenant_is_reported(self):
        sub = _valid_submission()
        del sub["answers"]["P1"]["6.2"]
        problems = validate_submission(sub, TEMPLATE)
        assert any("P1.6.2: missing covenant" in p for p in problems)

    def test_unexpected_covenant_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.3"] = _filled()
        problems = validate_submission(sub, TEMPLATE)
        assert any("P1.6.3: unexpected covenant" in p for p in problems)


class TestCellContents:
    def test_unexpected_key_in_cell_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["confidence"] = 0.9
        problems = validate_submission(sub, TEMPLATE)
        assert any("unexpected key 'confidence'" in p for p in problems)

    def test_missing_key_in_cell_is_reported(self):
        sub = _valid_submission()
        del sub["answers"]["P1"]["6.1"]["evidence_txn_id"]
        problems = validate_submission(sub, TEMPLATE)
        assert any("missing key 'evidence_txn_id'" in p for p in problems)

    def test_invalid_status_value_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["status"] = "breach"
        problems = validate_submission(sub, TEMPLATE)
        assert any("status 'breach'" in p for p in problems)

    def test_null_status_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["status"] = None
        problems = validate_submission(sub, TEMPLATE)
        assert any("status None" in p for p in problems)

    def test_non_numeric_actual_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["actual"] = "1.68x"
        problems = validate_submission(sub, TEMPLATE)
        assert any("not numeric" in p for p in problems)

    def test_boolean_actual_is_reported_as_not_numeric(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["actual"] = True
        problems = validate_submission(sub, TEMPLATE)
        assert any("not numeric" in p for p in problems)

    def test_negative_actual_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["actual"] = -42.0
        problems = validate_submission(sub, TEMPLATE)
        assert any("negative" in p for p in problems)

    def test_null_actual_is_allowed(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["actual"] = None
        assert validate_submission(sub, TEMPLATE) == []

    def test_malformed_evidence_txn_id_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["evidence_txn_id"] = "not-a-txn-id"
        problems = validate_submission(sub, TEMPLATE)
        assert any("not a TXN-<scenario>-#### id" in p for p in problems)

    def test_evidence_txn_id_from_wrong_scenario_is_reported(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["evidence_txn_id"] = "TXN-B1-0001"
        problems = validate_submission(sub, TEMPLATE)
        assert any("does not belong to scenario P1" in p for p in problems)

    def test_null_evidence_txn_id_is_allowed(self):
        sub = _valid_submission()
        sub["answers"]["P1"]["6.1"]["evidence_txn_id"] = None
        assert validate_submission(sub, TEMPLATE) == []
