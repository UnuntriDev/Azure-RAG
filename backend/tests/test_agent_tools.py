"""Tests for the agent's calculator."""

import pytest

from app.services.agent.tools import calculate


@pytest.mark.parametrize(
    ("expression", "result"),
    [("(50+70)/2", "60.0"), ("2**10", "1024"), ("-7 % 3", "2"), ("2**-1", "0.5")],
)
def test_calculates(expression: str, result: str):
    assert calculate(expression) == result


def test_compound_interest_with_a_large_exponent_still_works():
    assert calculate("1000 * (1 + 0.05/365)**3650").startswith("1648.6")


@pytest.mark.parametrize(
    "expression",
    ["9**9**9", "(-9)**9**9", "10**99 * 10**99", "9" * 101 + "+1"],
)
def test_huge_numbers_are_refused(expression: str):
    assert "za duże" in calculate(expression)


def test_too_long_expression_is_refused():
    assert "za długie" in calculate("1+" * 1000 + "1")
