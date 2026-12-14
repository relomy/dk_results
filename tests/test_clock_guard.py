"""The real-clock guard (``tests/clock_guard.py``, #403/#411) fails stray reads and stale exemptions."""

import datetime
import email.utils
import time

import pytest
import time_machine

from tests.clock_guard import CLOCKS, EXEMPT, EXEMPTIONS_FILE, ClockGuard, ClockRead, teardown_problem

REAL_CLOCKS = {name: clock for clock, name in CLOCKS.items()}


@pytest.mark.parametrize("name", REAL_CLOCKS)
def test_a_real_clock_read_fails_and_says_how_to_fix_it(clock_guard: ClockGuard, name: str):
    with pytest.raises(ClockRead) as raised:
        REAL_CLOCKS[name]()

    message = str(raised.value)
    assert message.startswith(f"{name} at ")
    assert "inject `now`" in message
    assert "time_machine.travel(<fixed time>)" in message
    assert len(clock_guard.reads) == 1
    clock_guard.reads.clear()  # consumed: the test expected it


@pytest.mark.parametrize("name", REAL_CLOCKS)
def test_time_frozen_with_time_machine_passes(clock_guard: ClockGuard, name: str):
    with time_machine.travel(datetime.datetime(2026, 12, 13, 5, 42, tzinfo=datetime.UTC), tick=False):
        REAL_CLOCKS[name]()

    assert clock_guard.reads == []


def test_a_read_after_leaving_time_machine_fails_again(clock_guard: ClockGuard):
    with time_machine.travel(datetime.datetime(2026, 12, 13, tzinfo=datetime.UTC)):
        pass

    with pytest.raises(ClockRead):
        datetime.datetime.now()
    clock_guard.reads.clear()


def test_monotonic_clocks_are_allowed(clock_guard: ClockGuard):
    time.monotonic()
    time.perf_counter()

    assert clock_guard.reads == []


def test_a_read_inside_library_code_is_not_ours(clock_guard: ClockGuard):
    email.utils.formatdate()  # the stdlib reads time.time() itself

    assert clock_guard.reads == []


def test_a_stray_read_fails_at_teardown_even_if_the_code_swallowed_the_error():
    problem = teardown_problem("tests/x.py::t", ["time.time() at tests/x.py"], exempt=frozenset())

    assert problem is not None
    assert problem.startswith("Tests must not read the real clock.")
    assert problem.endswith("time.time() at tests/x.py")


def test_an_exempt_test_may_read_the_clock():
    exempt = frozenset({"tests/x.py::t"})

    assert teardown_problem("tests/x.py::t", ["time.time() at tests/x.py"], exempt=exempt) is None


def test_an_exempt_test_that_no_longer_reads_the_clock_is_stale():
    exempt = frozenset({"tests/x.py::t"})

    assert teardown_problem("tests/x.py::t", [], exempt=exempt) == (
        "tests/x.py::t no longer reads the real clock: delete its line from tests/clock_exemptions.list "
        "(the list only shrinks)."
    )


def test_a_clean_test_has_no_problem():
    assert teardown_problem("tests/x.py::t", [], exempt=frozenset()) is None


def test_the_exemption_file_is_sorted_and_unique():
    lines = [line for line in EXEMPTIONS_FILE.read_text(encoding="utf-8").splitlines() if not line.startswith("#")]

    assert lines == sorted(set(lines))
    assert frozenset(lines) == EXEMPT
