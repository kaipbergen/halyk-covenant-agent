"""Tests for ``jsonio.py``'s model-output parsing.

``parse_json`` sits in front of every stage that calls the model
(``classification.py``, ``extraction.py``, ``vision.py``, ...) and its own
docstring makes an explicit contract: tolerant of a markdown fence or a
stray sentence of commentary, strict about everything else. That contract
had no direct test anywhere in the suite -- only one incidental case, in
``test_vision.py``, that a parsed JSON list isn't mistaken for an object.
Given how much of the pipeline's determinism story (CLAUDE.md #13, #15)
rests on "the reply is JSON and nothing else", the parsing step that enforces
that boundary is worth pinning down on its own.

``read_json``/``write_json`` are covered too, for the round trip and the
non-ASCII content every Russian-language document in this corpus produces.
"""

from __future__ import annotations

import json

import pytest

from covenant_agent.jsonio import parse_json, read_json, write_json


class TestParseJsonHappyPath:
    def test_plain_object(self):
        assert parse_json('{"a": 1, "b": "two"}') == {"a": 1, "b": "two"}

    def test_plain_list(self):
        assert parse_json("[1, 2, 3]") == [1, 2, 3]

    def test_surrounding_whitespace_is_ignored(self):
        assert parse_json('  \n  {"a": 1}  \n  ') == {"a": 1}


class TestParseJsonFence:
    def test_json_tagged_fence_is_stripped(self):
        text = '```json\n{"a": 1}\n```'
        assert parse_json(text) == {"a": 1}

    def test_untagged_fence_is_stripped(self):
        text = '```\n{"a": 1}\n```'
        assert parse_json(text) == {"a": 1}

    def test_fence_with_no_trailing_newline_before_close(self):
        text = '```json\n{"a": 1}```'
        assert parse_json(text) == {"a": 1}


class TestParseJsonCommentaryFallback:
    def test_object_prefixed_by_a_sentence(self):
        text = 'Here is the result: {"a": 1, "b": 2}'
        assert parse_json(text) == {"a": 1, "b": 2}

    def test_object_prefixed_and_suffixed_by_commentary(self):
        text = 'Sure, here you go:\n{"a": 1}\nLet me know if you need more.'
        assert parse_json(text) == {"a": 1}

    def test_list_prefixed_by_a_sentence(self):
        text = "The matching ids are: [1, 2, 3]"
        assert parse_json(text) == [1, 2, 3]

    def test_prefers_object_span_when_braces_present(self):
        # The fallback tries "{...}" before "[...]" -- a reply that is a bare
        # object should not be mistaken for a list just because it contains one.
        text = 'Result: {"items": [1, 2, 3]}'
        assert parse_json(text) == {"items": [1, 2, 3]}


class TestParseJsonFailure:
    def test_unparseable_text_raises_value_error(self):
        with pytest.raises(ValueError, match="could not parse JSON"):
            parse_json("this is not JSON and has no braces either")

    def test_error_message_truncates_long_input(self):
        text = "no json here, " * 50
        with pytest.raises(ValueError) as exc_info:
            parse_json(text)
        assert len(str(exc_info.value)) < len(text)

    def test_malformed_braces_still_raise(self):
        with pytest.raises(ValueError):
            parse_json("{not: valid, json: at all}")


class TestReadWriteJson:
    def test_round_trips_a_value(self, tmp_path):
        path = tmp_path / "out.json"
        value = {"scenario_id": "P1", "actual": 1.71, "items": [1, 2, 3]}

        write_json(path, value)

        assert read_json(path) == value

    def test_creates_parent_directories(self, tmp_path):
        path = tmp_path / "nested" / "dir" / "out.json"

        write_json(path, {"a": 1})

        assert path.exists()

    def test_non_ascii_content_is_written_literally_not_escaped(self, tmp_path):
        path = tmp_path / "out.json"

        write_json(path, {"organisation": "Шымкентский НПЗ"})

        raw = path.read_text(encoding="utf-8")
        assert "Шымкентский НПЗ" in raw
        assert "\\u" not in raw

    def test_write_json_accepts_string_paths_too(self, tmp_path):
        path = str(tmp_path / "out.json")

        write_json(path, {"a": 1})

        assert read_json(path) == {"a": 1}
