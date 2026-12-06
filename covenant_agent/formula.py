"""A tiny expression language for covenant metrics.

The model reads each Article 6 clause and writes down *what to compute* as an
expression over named quantities; this module is what actually computes it. That
split is deliberate: interpreting "the larger of payroll and utilities, not their
sum" is a reading task, while dividing one number by another is not, and letting
a language model do arithmetic is how silent numeric errors get in.

The grammar is only what the covenants need -- names, numbers, ``+ - * /``,
parentheses, and ``max``/``min`` -- and it is enforced by walking Python's own
parse tree and rejecting every node type outside that list. An expression
referring to a quantity the pipeline cannot produce fails loudly here rather
than silently evaluating to zero.
"""

from __future__ import annotations

import ast
import math

ALLOWED_FUNCTIONS = {"max": max, "min": min, "abs": abs}

_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.USub,
    ast.UAdd,
    ast.Name,
    ast.Load,
    ast.Call,
    ast.Constant,
)


class FormulaError(ValueError):
    """Raised when an expression is malformed, unsafe, or names an unknown term."""


def names_used(expression: str) -> set[str]:
    """Every quantity an expression depends on (excluding function names)."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"cannot parse {expression!r}: {exc}") from exc
    return {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id not in ALLOWED_FUNCTIONS
    }


def evaluate(expression: str, values: dict[str, float]) -> float:
    """Evaluate *expression* against *values*.

    Division by zero is reported rather than returned as infinity: a covenant
    whose denominator is zero has not been computed, and dressing that up as a
    number would produce a confident wrong answer.
    """
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"cannot parse {expression!r}: {exc}") from exc

    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise FormulaError(f"disallowed syntax {type(node).__name__} in {expression!r}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in ALLOWED_FUNCTIONS:
                raise FormulaError(f"disallowed call in {expression!r}")

    missing = names_used(expression) - values.keys()
    if missing:
        raise FormulaError(f"{expression!r} needs unknown quantities: {sorted(missing)}")

    result = _eval(tree.body, values)
    if not isinstance(result, (int, float)) or isinstance(result, bool):
        raise FormulaError(f"{expression!r} did not evaluate to a number")
    if math.isnan(result) or math.isinf(result):
        raise FormulaError(f"{expression!r} evaluated to {result}")
    return float(result)


def _eval(node: ast.AST, values: dict[str, float]) -> float:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise FormulaError(f"non-numeric constant {node.value!r}")
        return float(node.value)
    if isinstance(node, ast.Name):
        value = values[node.id]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise FormulaError(f"non-numeric value for {node.id!r}: {value!r}")
        return float(value)
    if isinstance(node, ast.UnaryOp):
        operand = _eval(node.operand, values)
        return -operand if isinstance(node.op, ast.USub) else operand
    if isinstance(node, ast.BinOp):
        left, right = _eval(node.left, values), _eval(node.right, values)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise FormulaError("division by zero")
            return left / right
    if isinstance(node, ast.Call):
        return float(ALLOWED_FUNCTIONS[node.func.id](*(_eval(a, values) for a in node.args)))
    raise FormulaError(f"unsupported expression node {type(node).__name__}")
