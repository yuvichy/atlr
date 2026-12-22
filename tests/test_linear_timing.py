"""The scaling check behind every "linear time" test: it passes linear work and fails the rest."""

import re

import pytest
from linear_timing import assert_costs_at_most, assert_linear, cost_ratio, growth, repeat_to

_GREEDY_THEN_MISSING = re.compile(r"[a@.]+x")  # textbook quadratic backtracking: no x anywhere
_LINEAR = re.compile(r"a@")


def test_linear_and_n_log_n_work_pass() -> None:
    assert_linear(lambda size: lambda: _LINEAR.findall(repeat_to("a@", size)), 200_000)
    assert_linear(lambda size: lambda: sorted(repeat_to("zyx", size)), 200_000)


def test_a_backtracking_regex_fails() -> None:
    make = lambda size: lambda: _GREEDY_THEN_MISSING.search(repeat_to("a@.", size))
    with pytest.raises(AssertionError, match="took .*x the time"):
        assert_linear(make, 6_000)


def test_a_quadratic_python_loop_fails() -> None:
    def quadratic(text: str) -> int:
        return sum(text.count("a", i) for i in range(len(text)))

    with pytest.raises(AssertionError, match="took .*x the time"):
        assert_linear(lambda size: lambda: quadratic(repeat_to("ab", size)), 8_000)


def test_work_that_never_sees_the_size_proves_nothing() -> None:
    capped = lambda size: lambda: _LINEAR.findall(repeat_to("a@", size)[:1000])
    with pytest.raises(AssertionError, match="proves nothing"):
        assert_linear(capped, 200_000)
    assert_linear(capped, 200_000, must_grow=False)


def test_a_catastrophic_regex_fails_instead_of_hanging() -> None:
    exponential = re.compile(r"(a+)+b")  # 2**n paths on a run of "a" with no "b"
    make = lambda size: lambda: exponential.match("a" * size)
    with pytest.raises(AssertionError, match="still running after"):
        growth(make, 4 * 60, timeout=0.5)


def test_work_beyond_the_baseline_is_measured_against_it() -> None:
    text = repeat_to("ab", 4_000)
    parse = lambda: text.split("b")
    assert_costs_at_most(lambda: (text.split("b"), text.count("a")), parse)
    quadratic = lambda: (text.split("b"), sum(text.count("a", i) for i in range(len(text))))
    with pytest.raises(AssertionError, match="x the time of its baseline"):
        assert_costs_at_most(quadratic, parse, label="quadratic")
    with pytest.raises(AssertionError, match="still running after"):
        cost_ratio(lambda: exponential_match(26), parse, timeout=0.5)


def exponential_match(size: int) -> object:
    return re.match(r"(a+)+b", "a" * size)
