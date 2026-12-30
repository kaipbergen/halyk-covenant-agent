"""Tests for ``vision.py``'s JSON handling and table rendering.

``vision.py`` reads pages whose content is a raster image -- EBITDA add-back
schedules, KYC ownership tables -- by voting across repeated model calls
(``KimiClient.vision_consensus``, tested separately for its own voting logic).
What's untested here is everything downstream of that call: ``read_identity``
and ``read_table`` have to tolerate a call that raises, or that returns
something that isn't a JSON object, without that turning into an unhandled
exception partway through a run; and ``render_table`` flattens whatever shape
comes back into the plain text the rest of the pipeline's prompts consume.

A stub client fakes just ``vision_consensus(...)`` -- no network, no cache,
no real image files (the paths passed through are never opened by this
module, only forwarded).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from covenant_agent.llm import LlmCallFailed
from covenant_agent.vision import read_identity, read_table, render_table


class StubClient:
    """Fakes the one method these readers call: ``.vision_consensus(...)``."""

    def __init__(self, response: str | None = None, raises: Exception | None = None):
        self._response = response
        self._raises = raises
        self.calls: list[tuple[str, list[Path]]] = []

    def vision_consensus(self, prompt, image_paths, max_tokens):
        self.calls.append((prompt, image_paths))
        if self._raises is not None:
            raise self._raises
        return self._response


class TestReadIdentity:
    def test_parses_a_well_formed_reply(self):
        client = StubClient(
            json.dumps({"organisation": "Shymkent Refinery JSC", "account_id": "ACC-7204", "doc_title": "Audit Notes"})
        )

        result = read_identity(client, Path("/fake/page.png"))

        assert result == {
            "organisation": "Shymkent Refinery JSC",
            "account_id": "ACC-7204",
            "doc_title": "Audit Notes",
        }

    def test_passes_the_image_path_through_unopened(self):
        client = StubClient(json.dumps({"organisation": None, "account_id": None, "doc_title": None}))
        image = Path("/fake/page.png")

        read_identity(client, image)

        [(prompt, image_paths)] = client.calls
        assert image_paths == [image]
        assert "JSON" in prompt

    def test_llm_call_failed_yields_empty_dict_rather_than_raising(self):
        client = StubClient(raises=LlmCallFailed("vision", 3, 4000, "boom"))

        assert read_identity(client, Path("/fake/page.png")) == {}

    def test_unparseable_reply_yields_empty_dict(self):
        client = StubClient("not json at all")

        assert read_identity(client, Path("/fake/page.png")) == {}

    def test_a_json_list_is_not_treated_as_a_result(self):
        """``parse_json`` happily parses a list -- the reader must reject
        anything that isn't the expected object shape, not just anything JSON."""
        client = StubClient(json.dumps(["organisation", "account_id"]))

        assert read_identity(client, Path("/fake/page.png")) == {}


class TestReadTable:
    def test_parses_a_well_formed_reply(self):
        payload = {
            "heading": "EBITDA Adjustments",
            "columns": ["Item", "Amount"],
            "rows": [["Flood remediation", "481,247.63"]],
            "rule_text": "Only items exceeding $50,000 qualify.",
            "threshold_value": 50000,
            "threshold_unit": "usd",
        }
        client = StubClient(json.dumps(payload))

        assert read_table(client, Path("/fake/page.png")) == payload

    def test_missing_rows_and_columns_default_to_empty_lists(self):
        client = StubClient(json.dumps({"heading": "No table here", "rule_text": None}))

        result = read_table(client, Path("/fake/page.png"))

        assert result["rows"] == []
        assert result["columns"] == []
        assert result["heading"] == "No table here"

    def test_llm_call_failed_yields_empty_dict(self):
        client = StubClient(raises=LlmCallFailed("vision", 3, 4000, "boom"))

        assert read_table(client, Path("/fake/page.png")) == {}

    def test_unparseable_reply_yields_empty_dict(self):
        client = StubClient("")

        assert read_table(client, Path("/fake/page.png")) == {}

    def test_a_json_list_is_not_treated_as_a_result(self):
        client = StubClient(json.dumps([1, 2, 3]))

        assert read_table(client, Path("/fake/page.png")) == {}


class TestRenderTable:
    def test_empty_payload_renders_to_empty_string(self):
        assert render_table({}) == ""

    def test_renders_heading_columns_rows_and_rule_in_order(self):
        payload = {
            "heading": "EBITDA Adjustments",
            "columns": ["Item", "Amount"],
            "rows": [["Flood remediation", "481,247.63"], ["Demurrage dispute", "342,905.28"]],
            "rule_text": "Only items exceeding $50,000 qualify.",
        }

        rendered = render_table(payload)

        assert rendered.splitlines() == [
            "EBITDA Adjustments",
            "Item | Amount",
            "Flood remediation | 481,247.63",
            "Demurrage dispute | 342,905.28",
            "Only items exceeding $50,000 qualify.",
        ]

    def test_missing_optional_fields_are_simply_omitted(self):
        payload = {"rows": [["A", "1"]]}

        assert render_table(payload) == "A | 1"

    def test_none_cells_render_as_empty_string_not_the_word_none(self):
        payload = {"rows": [["Item", None, "3"]]}

        assert render_table(payload) == "Item |  | 3"

    def test_a_row_that_is_not_a_list_is_wrapped_as_a_single_cell(self):
        payload = {"rows": ["a bare string row"]}

        assert render_table(payload) == "a bare string row"
