"""Tests for the pure matching logic in ``covenant_agent.linking``.

``accounts_in_text`` and ``_normalise_name`` are the two functions in this
module that run on raw text with no LLM involved, so they are exactly the
kind of logic that should be pinned down rather than only exercised by eye
during recon -- see DEVLOG 2026-12-06. Both are documented as defending
against a specific corpus trap (letter-spaced headers, near-duplicate
borrower names); these tests cover those traps directly.
"""

from __future__ import annotations

from covenant_agent.linking import _normalise_name, accounts_in_text


class TestAccountsInText:
    def test_plain_account_id_matches(self):
        text = "Заёмщик: Ekibastuz Power Services JSC, счёт ACC-7805."
        assert accounts_in_text(text, ["ACC-7805", "ACC-7201"]) == ["ACC-7805"]

    def test_letter_spaced_header_still_matches(self):
        # Document titles are typeset with letter spacing that survives text
        # extraction as literal spaces: "A C C - 7 8 0 4" instead of "ACC-7804".
        text = "A C C - 7 8 0 4\n\nAudit notes for the period."
        assert accounts_in_text(text, ["ACC-7804"]) == ["ACC-7804"]

    def test_no_known_account_present_returns_empty(self):
        text = "This document never mentions any account code at all."
        assert accounts_in_text(text, ["ACC-7801", "ACC-7802"]) == []

    def test_shorter_id_is_not_shadowed_as_substring_of_longer_one(self):
        # ACC-780 is a prefix of ACC-7804; only the id that is genuinely
        # present (ACC-7804) should be reported.
        text = "Reference account ACC-7804 on this statement."
        assert accounts_in_text(text, ["ACC-780", "ACC-7804"]) == ["ACC-7804"]

    def test_two_genuinely_distinct_accounts_both_match(self):
        text = "Transfer between ACC-7801 and ACC-7802 recorded this period."
        assert accounts_in_text(text, ["ACC-7801", "ACC-7802"]) == ["ACC-7801", "ACC-7802"]

    def test_falsy_known_identifiers_are_ignored(self):
        text = "ACC-7801 appears here."
        assert accounts_in_text(text, ["ACC-7801", "", None]) == ["ACC-7801"]


class TestNormaliseName:
    def test_punctuation_and_case_are_ignored(self):
        assert _normalise_name("Aktau Holdings L.L.P.") == _normalise_name("Aktau Holdings LLP")

    def test_whitespace_is_collapsed(self):
        assert _normalise_name("Shymkent   Refinery  Services JSC") == "shymkent refinery services jsc"

    def test_near_duplicate_names_stay_distinct(self):
        # The whole point of using account_id as the join key instead of fuzzy
        # name matching: these two must NOT normalise to the same string.
        assert _normalise_name("Shymkent Refinery Services JSC") != _normalise_name(
            "Shymkent Refinery JSC"
        )

    def test_none_and_empty_name_normalise_to_empty_string(self):
        assert _normalise_name(None) == ""
        assert _normalise_name("") == ""
