"""Tests for the restricted expression evaluator in ``covenant_agent.formula``.

This module is the one place in the pipeline that runs an expression a language
model wrote, so its job is twofold: compute the allowed grammar correctly, and
refuse everything outside it. Both halves are covered here -- the second one
is a security boundary, not just a correctness one.
"""

from __future__ import annotations

import pytest

from covenant_agent.formula import FormulaError, evaluate, names_used


class TestArithmetic:
    def test_basic_operators(self):
        assert evaluate("A + B", {"A": 2, "B": 3}) == 5
        assert evaluate("A - B", {"A": 2, "B": 3}) == -1
        assert evaluate("A * B", {"A": 2, "B": 3}) == 6
        assert evaluate("A / B", {"A": 6, "B": 3}) == 2

    def test_parentheses_and_precedence(self):
        assert evaluate("(A + B) / C", {"A": 1, "B": 3, "C": 2}) == 2
        assert evaluate("A + B / C", {"A": 1, "B": 4, "C": 2}) == 3

    def test_unary_minus(self):
        assert evaluate("-A", {"A": 5}) == -5
        assert evaluate("-A + B", {"A": 5, "B": 3}) == -2

    def test_max_min(self):
        assert evaluate("max(A, B)", {"A": 1, "B": 2}) == 2
        assert evaluate("min(A, B)", {"A": 1, "B": 2}) == 1
        assert evaluate("max(A, B, C)", {"A": 1, "B": 5, "C": 3}) == 5

    def test_literal_constants_allowed(self):
        assert evaluate("A / 100", {"A": 50}) == 0.5

    def test_division_by_zero_raises(self):
        with pytest.raises(FormulaError, match="division by zero"):
            evaluate("A / B", {"A": 1, "B": 0})

    def test_nan_and_inf_results_are_rejected(self):
        # 0/0 is caught by the zero-division guard before it ever produces nan,
        # but a formula can still reach inf/nan through other combinations of
        # allowed operators -- that path must be rejected too.
        with pytest.raises(FormulaError):
            evaluate("A / B", {"A": float("inf"), "B": 1})


class TestNameResolution:
    def test_names_used_excludes_function_names(self):
        assert names_used("max(A, B) / C") == {"A", "B", "C"}

    def test_unknown_quantity_raises(self):
        with pytest.raises(FormulaError, match="unknown quantities"):
            evaluate("A + B", {"A": 1})

    def test_missing_quantity_is_named_in_the_error(self):
        with pytest.raises(FormulaError, match=r"\['B', 'C'\]"):
            evaluate("A + B + C", {"A": 1})


class TestSandbox:
    """Every one of these must be rejected: this grammar is run on text an LLM wrote."""

    @pytest.mark.parametrize(
        "expression",
        [
            "A ** B",  # power is not in the allowed grammar
            "__import__('os').system('echo hi')",
            "().__class__",
            "A if B else C",
            "[A for A in (1, 2)]",
            "lambda: 1",
            "A; B",
            "open('x')",
            "sum((A, B))",  # not in ALLOWED_FUNCTIONS
            "A.bit_length()",
        ],
    )
    def test_disallowed_syntax_is_rejected(self, expression):
        with pytest.raises(FormulaError):
            evaluate(expression, {"A": 1, "B": 2, "C": 3})

    def test_non_numeric_constant_rejected(self):
        with pytest.raises(FormulaError):
            evaluate("A", {"A": "not a number"})  # type: ignore[dict-item]

    def test_boolean_constant_rejected(self):
        # bool is a subclass of int in Python; the evaluator must not let a
        # True/False literal pass itself off as 1/0.
        with pytest.raises(FormulaError):
            evaluate("A", {"A": True})  # type: ignore[dict-item]

    def test_unparseable_expression_raises(self):
        with pytest.raises(FormulaError, match="cannot parse"):
            evaluate("A +", {"A": 1})
