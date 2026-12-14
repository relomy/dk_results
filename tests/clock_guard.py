"""Test-time guard: no test may read the real wall clock (#403, #411).

Registered by ``tests/conftest.py``. While a test runs, ``sys.monitoring`` watches every call to
``datetime.datetime.now``, ``datetime.datetime.utcnow``, ``datetime.date.today`` and ``time.time``.
A call made from this repo's code (``src/``, ``tests/``, top-level scripts) raises ``ClockRead``.
Not flagged: calls from library code, ``time.monotonic``, and any call made while
``time_machine.travel(...)`` is active, so frozen time passes.

Fix a failure by injecting ``now`` into the code under test, or by wrapping the test in
``time_machine.travel(<fixed time>)``.

Exemptions: ``tests/clock_exemptions.list`` lists the node IDs of tests that still read the real
clock (one per line, sorted, ``#`` comments). It may only shrink:

- an exempt test that no longer reads the real clock fails, so delete its line;
- an entry naming a test that no longer exists in a collected module fails the run;
- never add a line to make a new test pass; inject the clock.

Limits: a read through a callable that library code invokes (``sorted(key=time.time)``) is not
seen, and one raised ``ClockRead`` that code under test swallows still fails the test at teardown.
"""

import datetime
import os
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import BuiltinFunctionType, CodeType
from typing import Any

import pytest
import time_machine

REPO_ROOT = Path(__file__).resolve().parents[1]
EXEMPTIONS_FILE = Path(__file__).with_name("clock_exemptions.list")

CLOCKS: dict[Any, str] = {
    datetime.datetime.now: "datetime.datetime.now()",
    datetime.datetime.utcnow: "datetime.datetime.utcnow()",  # ty: ignore[deprecated]
    datetime.date.today: "datetime.date.today()",
    time.time: "time.time()",
}

FIX = (
    "Tests must not read the real clock. Fix: inject `now` into the code under test, "
    "or wrap the test in `time_machine.travel(<fixed time>)`."
)


class ClockRead(AssertionError):
    """A test read the real wall clock from this repo's code."""


def load_exemptions(path: Path = EXEMPTIONS_FILE) -> frozenset[str]:
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return frozenset(line for line in lines if line and not line.startswith("#"))


EXEMPT = load_exemptions()


def teardown_problem(nodeid: str, reads: list[str], exempt: frozenset[str] = EXEMPT) -> str | None:
    """Return why the test fails at teardown, or ``None``."""
    if nodeid in exempt and not reads:
        return (
            f"{nodeid} no longer reads the real clock: delete its line from tests/clock_exemptions.list "
            "(the list only shrinks)."
        )
    if nodeid not in exempt and reads:
        return f"{FIX}\n" + "\n".join(reads)
    return None


@dataclass
class ClockGuard:
    """The real-clock reads of the running test."""

    nodeid: str | None = None
    reads: list[str] = field(default_factory=list)
    call_failed: bool = False
    _is_repo_code: dict[CodeType, bool] = field(default_factory=dict)

    def is_repo_code(self, code: CodeType) -> bool:
        # realpath on both sides: macOS /tmp is a symlink to /private/tmp.
        known = self._is_repo_code.get(code)
        if known is None:
            parts = Path(os.path.realpath(code.co_filename)).parts
            root = REPO_ROOT.parts
            known = parts[: len(root)] == root and not {".venv", "site-packages"} & set(parts)
            self._is_repo_code[code] = known
        return known

    def on_call(self, code: CodeType, _offset: int, callee: object, _arg0: object):
        if type(callee) is not BuiltinFunctionType or callee not in CLOCKS:
            return None if self.is_repo_code(code) else sys.monitoring.DISABLE
        if self.nodeid is None or time_machine.traveller_stack or not self.is_repo_code(code):
            return None
        read = f"{CLOCKS[callee]} at {code.co_filename}"
        self.reads.append(read)
        if self.nodeid not in EXEMPT:
            raise ClockRead(f"{read}\n{FIX}")
        return None


GUARD = ClockGuard()
_TOOL = sys.monitoring.PROFILER_ID


def pytest_configure(config: pytest.Config) -> None:
    sys.monitoring.use_tool_id(_TOOL, "clock_guard")
    sys.monitoring.register_callback(_TOOL, sys.monitoring.events.CALL, GUARD.on_call)
    sys.monitoring.set_events(_TOOL, sys.monitoring.events.CALL)


def pytest_unconfigure(config: pytest.Config) -> None:
    sys.monitoring.set_events(_TOOL, 0)
    sys.monitoring.free_tool_id(_TOOL)


_collected: set[str] = set()


def pytest_itemcollected(item: pytest.Item) -> None:
    _collected.add(item.nodeid)


def pytest_collection_finish(session: pytest.Session) -> None:
    modules = {nodeid.split("::")[0] for nodeid in _collected}
    missing = sorted(e for e in EXEMPT if e.split("::")[0] in modules and e not in _collected)
    if missing:
        raise pytest.UsageError(
            "tests/clock_exemptions.list names tests that no longer exist; delete:\n" + "\n".join(missing)
        )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]):
    report = yield
    if report.when == "call":
        GUARD.call_failed = report.failed
    return report


@pytest.fixture(autouse=True)
def clock_guard(request: pytest.FixtureRequest) -> Iterator[ClockGuard]:
    """Watch the test for real-clock reads; fail on a stray read or a stale exemption."""
    GUARD.nodeid, GUARD.reads, GUARD.call_failed = request.node.nodeid, [], False
    yield GUARD
    # A test that already failed is red; its stray read is not reported twice.
    problem = None if GUARD.call_failed else teardown_problem(GUARD.nodeid, GUARD.reads)
    GUARD.nodeid = None
    if problem:
        pytest.fail(problem, pytrace=False)
