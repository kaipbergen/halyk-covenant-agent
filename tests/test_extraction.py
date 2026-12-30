"""Tests for extraction.py's pure text-slicing, validation, and derivation logic.

The model call itself is faked with a stub client; everything exercised here
is logic that runs on the prompt text before the call or on the parsed JSON
after it -- the same split test_classification.py and test_classify_one.py
used for their modules (DEVLOG 2026-12-11's "ideas for next time").

``read_group_figures``'s PP&E-rollforward arithmetic is pinned to the exact
worked example in CLAUDE.md #12 (closing 154,050,122.81 / opening
148,028,989.69 / depreciation 15,826,229.43 -> group capex 21,847,362.55),
since that is the one figure in this module known to be right against the
public ground truth.
"""

from __future__ import annotations

import json

import pytest

from covenant_agent.extraction import (
    _ask,
    _covenant_article,
    _covenant_supplement,
    _strip_page_markers,
    _warn_if_transactions_missed,
    read_covenants,
    read_group_figures,
)
from covenant_agent.linking import LinkedDoc


def _doc(doc_id="doc1", role="loan_agreement") -> LinkedDoc:
    return LinkedDoc(
        doc_id=doc_id, role=role, superseded=False, organisation=None, account_id=None
    )


def _write_text(tmp_path, monkeypatch, doc_id: str, text: str) -> None:
    monkeypatch.setattr("covenant_agent.linking.TEXT_DIR", tmp_path)
    (tmp_path / f"{doc_id}.txt").write_text(text, encoding="utf-8")


class StubClient:
    """Returns one canned response per call, in order."""

    def __init__(self, responses: list):
        self._responses = list(responses)
        self.calls = 0

    def chat(self, messages, max_tokens, use_cache=True):
        self.calls += 1
        if not self._responses:
            raise AssertionError("StubClient called more times than it has responses for")
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return json.dumps(response) if not isinstance(response, str) else response


class TestCovenantArticle:
    def test_extracts_between_the_covenant_heading_and_the_next_article(self):
        text = (
            "intro text\n"
            "Статья 6 — Финансовые ковенанты\n"
            "6.1 content here\n"
            "Статья 7 — Прочие условия\n"
            "unrelated trailing text"
        )
        article = _covenant_article(text)
        assert "6.1 content here" in article
        assert "Статья 7" not in article
        assert "intro text" not in article

    def test_falls_back_to_the_first_12000_chars_without_a_heading(self):
        text = "no covenant heading anywhere " * 1000
        article = _covenant_article(text)
        assert article == text[:12000]

    def test_non_breaking_spaces_in_the_heading_do_not_block_the_match(self):
        text = "Статья\xa06\xa0—\xa0Финансовые\xa0ковенанты\n6.1 content"
        article = _covenant_article(text)
        assert "6.1 content" in article

    def test_accepts_the_statyi_genitive_spelling(self):
        text = "см. раздел. Статьи 6 — Финансовые ковенанты\n6.1 content\nStатья 7 —"
        article = _covenant_article(text)
        assert "6.1 content" in article


class TestCovenantSupplement:
    def test_returns_text_from_the_marker_onward(self):
        text = "boilerplate accounting policy\nДОПОЛНЕНИЕ О СОБЛЮДЕНИИ КОВЕНАНТОВ\nreal disclosure"
        supplement = _covenant_supplement(text)
        assert supplement.startswith("ДОПОЛНЕНИЕ")
        assert "boilerplate" not in supplement

    def test_returns_the_whole_document_when_the_marker_is_absent(self):
        text = "no marker here at all"
        assert _covenant_supplement(text) == text


class TestStripPageMarkers:
    def test_removes_page_marker_lines_only(self):
        text = "===== PAGE 1 =====\nreal content\n===== PAGE 2 =====\nmore content"
        stripped = _strip_page_markers(text)
        assert "PAGE" not in stripped
        assert "real content" in stripped
        assert "more content" in stripped


class TestAsk:
    def test_returns_the_parsed_dict_on_first_success(self):
        client = StubClient([{"a": 1}])
        assert _ask(client, "prompt") == {"a": 1}
        assert client.calls == 1

    def test_retries_past_unparseable_json(self):
        client = StubClient(["not json {{{", {"a": 1}])
        assert _ask(client, "prompt") == {"a": 1}
        assert client.calls == 2

    def test_retries_past_a_non_dict_payload(self):
        client = StubClient([[1, 2, 3], {"a": 1}])
        assert _ask(client, "prompt") == {"a": 1}

    def test_retries_past_a_raised_error(self):
        client = StubClient([RuntimeError("boom"), {"a": 1}])
        assert _ask(client, "prompt") == {"a": 1}

    def test_returns_empty_dict_after_exhausting_every_attempt(self):
        client = StubClient(["not json"] * 3)
        assert _ask(client, "prompt", attempts=3) == {}
        assert client.calls == 3


class TestReadCovenants:
    def test_unknown_quantity_in_metric_is_flagged_but_kept(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "Статья 6 — ковенанты\n6.1 ...")
        client = StubClient(
            [{"covenants": [{"clause": "6.1", "metric": "NOT_A_REAL_QUANTITY"}]}]
        )

        specs = read_covenants(client, _doc())

        assert "error" in specs["6.1"]
        assert "NOT_A_REAL_QUANTITY" in specs["6.1"]["error"]

    def test_known_quantity_in_metric_has_no_error(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "Статья 6 — ковенанты\n6.1 ...")
        client = StubClient(
            [{"covenants": [{"clause": "6.1", "metric": "REVENUE - OPERATING_EXPENSES"}]}]
        )

        specs = read_covenants(client, _doc())

        assert "error" not in specs["6.1"]

    def test_unparseable_metric_is_flagged_without_raising(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "Статья 6 — ковенанты\n6.1 ...")
        client = StubClient([{"covenants": [{"clause": "6.1", "metric": "REVENUE +"}]}])

        specs = read_covenants(client, _doc())

        assert "unparseable metric" in specs["6.1"]["error"]

    def test_a_clause_missing_its_metric_is_skipped(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "Статья 6 — ковенанты\n6.1 ...")
        client = StubClient([{"covenants": [{"clause": "6.1", "metric": ""}]}])

        specs = read_covenants(client, _doc())

        assert specs == {}


class TestWarnIfTransactionsMissed:
    def test_a_cited_txn_captured_somewhere_in_the_payload_is_not_flagged(self):
        doc = _doc(doc_id="auditdoc", role="audit_notes")
        body = "Операция TXN-P7-0033 реклассифицирована."
        payload = {"reclassifications": [{"txn_id": "TXN-P7-0033"}]}
        merged: dict = {}

        _warn_if_transactions_missed(doc, body, payload, merged)

        assert "unresolved_references" not in merged

    def test_a_cited_txn_absent_from_every_finding_is_flagged(self):
        doc = _doc(doc_id="auditdoc", role="audit_notes")
        body = "Операция TXN-P7-0033 упомянута, но ни во что не вошла."
        payload = {"reclassifications": []}
        merged: dict = {}

        _warn_if_transactions_missed(doc, body, payload, merged)

        assert merged["unresolved_references"] == [
            {"txn_id": "TXN-P7-0033", "doc_id": "auditdoc", "role": "audit_notes"}
        ]

    def test_no_txn_ids_in_the_body_leaves_merged_untouched(self):
        doc = _doc()
        merged: dict = {}

        _warn_if_transactions_missed(doc, "no transaction ids here", {}, merged)

        assert merged == {}


class TestReadGroupFigures:
    def test_no_documents_returns_empty_without_calling_the_model(self):
        client = StubClient([])
        assert read_group_figures(client, []) == {}
        assert client.calls == 0

    def test_stated_capex_is_used_directly_without_a_rollforward(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient([{"group_capex_stated": 99.0, "ppe_opening": 1, "ppe_closing": 2, "depreciation": 3}])

        result = read_group_figures(client, [_doc(role="group_report")])

        assert result["group_capex"] == 99.0

    def test_ppe_rollforward_matches_the_documented_worked_example(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient(
            [
                {
                    "ppe_opening": 148028989.69,
                    "ppe_closing": 154050122.81,
                    "depreciation": 15826229.43,
                    "no_disposals": True,
                }
            ]
        )

        result = read_group_figures(client, [_doc(role="group_report")])

        assert result["group_capex"] == pytest.approx(21847362.55, abs=0.01)

    def test_disposals_are_added_back_into_the_rollforward(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient(
            [{"ppe_opening": 100.0, "ppe_closing": 150.0, "depreciation": 10.0, "disposals": 5.0}]
        )

        result = read_group_figures(client, [_doc(role="group_report")])

        assert result["group_capex"] == pytest.approx(150.0 - 100.0 + 10.0 + 5.0)

    def test_an_incomplete_rollforward_sets_no_group_capex(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient([{"ppe_opening": 100.0, "ppe_closing": 150.0, "depreciation": None}])

        result = read_group_figures(client, [_doc(role="group_report")])

        assert "group_capex" not in result

    def test_debt_sums_only_the_parts_that_are_present(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient([{"borrowings_current": 10.0, "borrowings_non_current": 20.0}])

        result = read_group_figures(client, [_doc(role="group_report")])

        assert result["group_total_debt"] == 30.0

    def test_no_debt_fields_present_sets_no_group_total_debt(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient([{}])

        result = read_group_figures(client, [_doc(role="group_report")])

        assert "group_total_debt" not in result

    def test_ebitda_adds_depreciation_to_operating_profit(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient([{"operating_profit": 100.0, "depreciation_amortisation": 20.0}])

        result = read_group_figures(client, [_doc(role="group_report")])

        assert result["group_ebitda"] == 120.0

    def test_missing_operating_profit_sets_no_group_ebitda(self, tmp_path, monkeypatch):
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient([{"depreciation_amortisation": 20.0}])

        result = read_group_figures(client, [_doc(role="group_report")])

        assert "group_ebitda" not in result

    def test_a_boolean_stated_capex_is_treated_as_missing_not_coerced_to_1_or_0(
        self, tmp_path, monkeypatch
    ):
        # bool is a subclass of int, so a malformed-but-JSON-valid
        # "group_capex_stated": true must not silently become group_capex=1.0
        # -- same bug class as formula.py's and pipeline.py's threshold
        # coercion (DEVLOG 2026-12-16), this time in the group-figures reader.
        # A complete rollforward is present too, so the correct behaviour is to
        # fall through to it rather than leave group_capex unset.
        _write_text(tmp_path, monkeypatch, "doc1", "consolidated report")
        client = StubClient(
            [
                {
                    "group_capex_stated": True,
                    "ppe_opening": 148028989.69,
                    "ppe_closing": 154050122.81,
                    "depreciation": 15826229.43,
                }
            ]
        )

        result = read_group_figures(client, [_doc(role="group_report")])

        assert result["group_capex"] == pytest.approx(21847362.55, abs=0.01)
