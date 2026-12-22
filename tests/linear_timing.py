"""Prove a call scales linearly without trusting the speed of the machine.

A wall-clock bound ("under one second") fails when the suite runs under coverage tracing or
on a loaded machine, and passes on a fast one whatever the complexity. So these helpers time
the same call on an input of size ``n // SCALE`` and of size ``n`` and compare the two: a
linear call takes about ``SCALE`` times as long on the larger input (4x), a quadratic one
``SCALE**2`` (16x), and catastrophic backtracking far more. Machine speed, load and tracing
overhead slow both sizes alike and cancel out of the ratio.

Noise is kept out by taking the best of several interleaved rounds (a busy moment only ever
adds time, so the minimum is the closest to the real cost), by repeating very fast calls until
each sample is long enough to time, and by switching the garbage collector off while timing.

A catastrophic (exponential) regression would not return at all, so each check runs under a
``TIMEOUT`` alarm and fails instead of hanging the suite. CPython's regex engine checks for
signals while it backtracks, so the alarm interrupts it too.

A ratio cannot tell linear from quadratic when the code under test calls something that is
itself superlinear: walking a parsed tree is linear, but parsing deep nesting is quadratic, so
a quadratic walk on top of it changes the ratio little. ``assert_costs_at_most`` instead times
the code against that part alone (``baseline``) on the same input, in the same rounds: the code
may cost only ``factor`` times as much, so any work of its own beyond that shows.

``assert_linear`` also checks the ratio from below (``must_grow``): when the two sizes do the
same work (a cap truncated both inputs, or the thunk ignores its size), the ratio is about 1
and the check would pass for a quadratic implementation too, so it fails instead.
"""

from __future__ import annotations

import gc
import math
import signal
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import FrameType

SCALE = 4
# Linear is ~4x and n log n ~4.5x; quadratic is 16x. 10x leaves room for noise either way.
SUPERLINEAR = 10.0
# Proof the larger input really did more work (linear with a fixed overhead stays well above).
MIN_GROWTH = 1.6
# The code under test may cost this many times its baseline: a linear pass over a parsed tree
# costs a fraction of the parse; a quadratic one costs many parses.
OVERHEAD = 3.0
ROUNDS = 5
MIN_ROUNDS = 3  # slow calls stop after this many once BUDGET is spent: long samples are steady
BUDGET = 1.0  # seconds
MIN_SAMPLE = 0.005  # seconds; faster calls are repeated until a sample is this long
MAX_LOOPS = 2000
TIMEOUT = 60.0  # seconds for one check; a linear one takes about 2 * BUDGET

Thunk = Callable[[], object]


def _per_call(thunk: Thunk, loops: int) -> float:
    start = time.perf_counter()
    for _ in range(loops):
        thunk()
    return (time.perf_counter() - start) / loops


@contextmanager
def _deadline(seconds: float) -> Iterator[None]:
    """Raise ``AssertionError`` in the timed code once ``seconds`` have passed (main thread
    with ``SIGALRM`` only; elsewhere there is no guard)."""
    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "SIGALRM"):
        yield
        return

    def expire(signum: int, frame: FrameType | None) -> None:
        raise AssertionError(f"still running after {seconds:g} s: far worse than linear")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def growth(
    make: Callable[[int], Thunk], n: int, *, scale: int = SCALE, timeout: float = TIMEOUT
) -> float:
    """Best-of-``ROUNDS`` time of ``make(n)()`` over that of ``make(n // scale)()``; fails
    after ``timeout`` seconds."""
    with _deadline(timeout):
        return _growth(make, n, scale)


def _growth(make: Callable[[int], Thunk], n: int, scale: int) -> float:
    small, large = _best_of(make(n // scale), make(n))
    return large / max(small, 1e-12)


def _best_of(*thunks: Thunk) -> list[float]:
    """Best-of-``ROUNDS`` seconds per call of each thunk, timed in interleaved rounds."""
    loops = []
    for thunk in thunks:
        first = _per_call(thunk, 1)  # also warms up: regex compiles, lazy imports
        loops.append(max(1, min(MAX_LOOPS, math.ceil(MIN_SAMPLE / max(first, 1e-9)))))
    best = [math.inf] * len(thunks)
    enabled = gc.isenabled()
    gc.disable()
    started = time.perf_counter()
    try:
        for done in range(1, ROUNDS + 1):
            for i, thunk in enumerate(thunks):
                best[i] = min(best[i], _per_call(thunk, loops[i]))
            if done >= MIN_ROUNDS and time.perf_counter() - started > BUDGET:
                break
    finally:
        if enabled:
            gc.enable()
    return best


def cost_ratio(subject: Thunk, baseline: Thunk, *, timeout: float = TIMEOUT) -> float:
    """Best-of-``ROUNDS`` time of ``subject()`` over that of ``baseline()``; fails after
    ``timeout`` seconds."""
    with _deadline(timeout):
        mine, base = _best_of(subject, baseline)
    return mine / max(base, 1e-12)


def assert_costs_at_most(
    subject: Thunk, baseline: Thunk, factor: float = OVERHEAD, *, label: str = ""
) -> float:
    """Fail when ``subject()`` takes ``factor`` times as long as ``baseline()`` or longer.

    ``baseline`` is the part of ``subject`` that is allowed to dominate (a parse of the same
    input): the rest of ``subject`` must cost less than ``factor - 1`` baselines."""
    ratio = cost_ratio(subject, baseline)
    where = f"{label}: " if label else ""
    assert ratio < factor, (
        f"{where}took {ratio:.1f}x the time of its baseline (allowed under {factor:g}x)"
    )
    return ratio


def assert_linear(
    make: Callable[[int], Thunk],
    n: int,
    *,
    must_grow: bool = True,
    limit: float = SUPERLINEAR,
    label: str = "",
) -> float:
    """Fail when ``SCALE`` times the input costs ``SUPERLINEAR`` times the time or more.

    ``make(size)`` builds the input of that size and returns the call to time. With
    ``must_grow`` the larger input must also cost at least ``MIN_GROWTH`` times as much, which
    proves the size actually reached the code under test. ``limit`` is the ratio that fails;
    pass ``SCALE**2 * 2.5`` to allow quadratic growth but still fail on catastrophic growth."""
    ratio = growth(make, n)
    where = f"{label}: " if label else ""
    assert ratio < limit, (
        f"{where}{SCALE}x the input took {ratio:.1f}x the time (linear is ~{SCALE}x)"
    )
    if must_grow:
        assert ratio > MIN_GROWTH, (
            f"{where}{SCALE}x the input took only {ratio:.2f}x the time: "
            "the size never reached the code, so the check proves nothing"
        )
    return ratio


def repeat_to(chunk: str, size: int) -> str:
    """``chunk`` repeated and cut to exactly ``size`` characters."""
    return (chunk * (size // len(chunk) + 1))[:size]
