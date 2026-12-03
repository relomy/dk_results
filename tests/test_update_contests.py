"""Tests for the update_contests CLI composition root.

The contest-completion workflow itself now lives in
`dk_results.completion_processor` (see tests/completion_processor/). This
module covers what remains here: config loading, sender wiring, processor
assembly, and ``main()``.
"""

import dataclasses
import logging
import os
import runpy
import sqlite3
import sys

import pytest

from dk_results import vip_lineups
from dk_results.cli import update_contests
from dk_results.config import RuntimeSettings


def _assert_traceback_is(record: logging.LogRecord, exc_type: type[BaseException]) -> None:
    assert isinstance(record.exc_info, tuple), "expected the error record to carry a traceback"
    assert record.exc_info[0] is exc_type


def _settings(**overrides: object) -> RuntimeSettings:
    base = RuntimeSettings(
        spreadsheet_id="sheet",
        dfs_state_dir=None,
        sheet_gids_file="sheet_gids.yaml",
        sheet_gid_map={"NBA": 10},
        discord_notifications_enabled=True,
        contest_warning_minutes=25,
        warning_schedule_file="contest_warning_schedules.yaml",
        warning_schedules={"default": [25], "nba": [60]},
        default_warning_schedule=[25],
        dashboard_base_url=None,
        bot_token=None,
        discord_log_file=None,
        discord_channel_id=None,
    )
    return dataclasses.replace(base, **overrides)


@pytest.fixture
def memory_conn():
    conn = sqlite3.connect(":memory:")
    try:
        yield conn
    finally:
        conn.close()


def test_sport_choices_filters_invalid():
    class DummySport(update_contests.Sport):
        name = ""

    choices = update_contests._sport_choices()
    assert "" not in choices


def test_build_discord_sender_ignores_notifications_flag():
    # The sender is built from credentials alone; whether notifications are
    # enabled is a separate decision injected into the processor. A disabled run
    # can still have a sender wired (held idle by the processor's gate).
    settings = _settings(bot_token="tok", discord_channel_id=123, discord_notifications_enabled=False)

    sender = update_contests._build_discord_sender(settings)

    assert isinstance(sender, update_contests.DiscordRest)


@pytest.mark.parametrize(
    "overrides",
    [
        {"bot_token": None, "discord_channel_id": None},
        {"bot_token": "tok", "discord_channel_id": None},
        {"bot_token": None, "discord_channel_id": 123},
    ],
)
def test_build_discord_sender_missing_config(overrides):
    assert update_contests._build_discord_sender(_settings(**overrides)) is None


def test_build_discord_sender_success_path():
    sender = update_contests._build_discord_sender(_settings(bot_token="tok", discord_channel_id=123))

    assert isinstance(sender, update_contests.DiscordRest)
    assert sender.token == "tok"
    assert sender.channel_id == 123


# ── VIP loading ──────────────────────────────────────────────────────────────


def test_load_vips_reads_names(tmp_path, monkeypatch):
    path = tmp_path / "vips.yaml"
    path.write_text("- FooBar\n- ' '\n- Alpha\n")
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *_parts: path)

    assert update_contests._load_vips() == ["FooBar", "Alpha"]


def test_load_vips_missing_file(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *_parts: tmp_path / "missing.yaml")
    caplog.set_level(logging.WARNING)
    assert update_contests._load_vips() == []
    assert caplog.messages == []


def test_load_vips_non_list_yaml_is_silent(tmp_path, monkeypatch, caplog):
    path = tmp_path / "vips.yaml"
    path.write_text("not_a_list: true")
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *_parts: path)

    assert update_contests._load_vips() == []
    assert caplog.messages == []


def test_load_vips_unparsable_yaml_returns_empty(tmp_path, monkeypatch, caplog):
    path = tmp_path / "vips.yaml"
    path.write_text("bad: yaml: :")
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *_parts: path)

    assert update_contests._load_vips() == []
    assert caplog.messages == [f"failed to load vips.yaml from {path}"]


def test_load_vips_directory_is_silent_empty_list(tmp_path, monkeypatch, caplog):
    (tmp_path / "vips.yaml").mkdir()
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *parts: tmp_path.joinpath(*parts))

    assert update_contests._load_vips() == []
    assert caplog.messages == []


def test_load_vips_fifo_is_silent_empty_list(tmp_path, monkeypatch, caplog):
    path = tmp_path / "vips.yaml"
    os.mkfifo(path)
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *_parts: path)

    def fail_open(*_args, **_kwargs):
        pytest.fail("FIFO must not be opened")

    monkeypatch.setattr("builtins.open", fail_open)
    assert update_contests._load_vips() == []
    assert caplog.messages == []


@pytest.mark.parametrize(
    "content", ["!!bool foo", "!!timestamp abc", "[" * 5000], ids=["bool-tag", "timestamp-tag", "deep-nesting"]
)
def test_load_vips_loader_internal_errors_return_empty(tmp_path, monkeypatch, caplog, content):
    # Explicit-tag and deep-nesting YAML raise KeyError, AttributeError and RecursionError.
    path = tmp_path / "vips.yaml"
    path.write_text(content)
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *_parts: path)

    assert update_contests._load_vips() == []
    assert caplog.messages == [f"failed to load vips.yaml from {path}"]


def test_load_vips_undecodable_bytes_returns_empty(tmp_path, monkeypatch):
    path = tmp_path / "vips.yaml"
    path.write_bytes(b"\xff\xfe\x00bad")
    monkeypatch.setattr(vip_lineups, "repo_file", lambda *_parts: path)

    assert update_contests._load_vips() == []


# ── Processor assembly ───────────────────────────────────────────────────────


def test_build_completion_processor_wires_collaborators(monkeypatch, memory_conn):
    conn = memory_conn

    class FakeSender:
        def send_message(self, message):  # pragma: no cover - not called here
            pass

    sender = FakeSender()
    fake_client = object()
    monkeypatch.setattr(update_contests, "_build_discord_sender", lambda _settings: sender)
    monkeypatch.setattr(update_contests, "_load_vips", lambda: ["FooBar"])
    monkeypatch.setattr(update_contests, "DraftKings", lambda: fake_client)

    processor = update_contests._build_completion_processor(conn, _settings())

    assert processor._results is fake_client
    assert processor._sender is sender
    assert isinstance(processor._presence, update_contests.VipPresence)
    _assert_standings_database_is_wired(processor._presence, conn)
    assert processor._config.vips == ["FooBar"]


def _assert_standings_database_is_wired(presence, conn):
    assert isinstance(presence._standings, update_contests.ContestDatabase)
    assert presence._standings.conn is conn


def test_build_completion_processor_wires_dashboard_origin(monkeypatch, memory_conn):
    monkeypatch.setattr(update_contests, "DraftKings", lambda: object())

    processor = update_contests._build_completion_processor(
        memory_conn, _settings(dashboard_base_url="https://dashboard.example")
    )

    assert processor._config.dashboard_base_url == "https://dashboard.example"


def test_build_completion_processor_threads_sheet_and_warning_settings(monkeypatch, memory_conn):
    monkeypatch.setattr(update_contests, "DraftKings", lambda: object())

    processor = update_contests._build_completion_processor(memory_conn, _settings())

    assert processor._config.spreadsheet_id == "sheet"
    assert processor._config.sheet_gid_map == {"NBA": 10}
    assert processor._config.warning_schedules == {"default": [25], "nba": [60]}
    assert processor._config.default_warning_schedule == [25]


def test_build_completion_processor_uses_stub_results_when_client_init_fails(monkeypatch, memory_conn):
    conn = memory_conn

    class FakeSender:
        def send_message(self, message):  # pragma: no cover - not called here
            pass

    def boom():
        raise RuntimeError("no cookies")

    monkeypatch.setattr(update_contests, "_build_discord_sender", lambda _settings: FakeSender())
    monkeypatch.setattr(update_contests, "_load_vips", lambda: ["FooBar"])
    monkeypatch.setattr(update_contests, "DraftKings", boom)

    processor = update_contests._build_completion_processor(conn, _settings())

    assert isinstance(processor._results, update_contests._UnavailableContestResults)
    assert processor._presence is None


def test_build_completion_processor_injects_enabled_flag(monkeypatch, memory_conn):
    conn = memory_conn

    class FakeSender:
        def send_message(self, message):  # pragma: no cover - not called here
            pass

    monkeypatch.setattr(update_contests, "_build_discord_sender", lambda _settings: FakeSender())
    monkeypatch.setattr(update_contests, "DraftKings", lambda: object())

    processor = update_contests._build_completion_processor(conn, _settings())

    assert processor._config.notifications_enabled is True
    assert processor._presence is not None


def test_build_completion_processor_disabled_wires_idle_sender(monkeypatch, memory_conn):
    # A disabled run still constructs the processor with a wired sender, but the
    # explicit gate is off, presence is skipped, and no VIPs are resolved.
    conn = memory_conn

    class FakeSender:
        def send_message(self, message):  # pragma: no cover - not called here
            pass

    sender = FakeSender()
    monkeypatch.setattr(update_contests, "_build_discord_sender", lambda _settings: sender)
    monkeypatch.setattr(update_contests, "_load_vips", lambda: ["FooBar"])
    monkeypatch.setattr(update_contests, "DraftKings", lambda: object())

    processor = update_contests._build_completion_processor(conn, _settings(discord_notifications_enabled=False))

    assert processor._config.notifications_enabled is False
    assert processor._sender is sender
    assert processor._presence is None
    assert processor._config.vips == []


def test_check_contests_for_completion_delegates_to_processor(monkeypatch, memory_conn):
    conn = memory_conn
    ran = {}

    class FakeProcessor:
        def run(self, passed_conn):
            ran["conn"] = passed_conn

    monkeypatch.setattr(update_contests, "_build_completion_processor", lambda _c, _s: FakeProcessor())

    update_contests.check_contests_for_completion(conn, _settings())

    assert ran["conn"] is conn


# ── main() ───────────────────────────────────────────────────────────────────


class _StubSchemaDb:
    def __init__(self, path):
        self.path = path

    def ensure_schema(self):
        pass

    def close(self):
        pass


def test_main_handles_sqlite_error_without_state_dir(monkeypatch):
    def boom(_path):
        raise sqlite3.Error("boom")

    monkeypatch.setattr(update_contests.sqlite3, "connect", boom)
    monkeypatch.setenv("DFS_STATE_DIR", "/tmp")
    update_contests.main()


def test_main_uses_dfs_common_schema_init(monkeypatch):
    calls = {"db_path": 0, "init_schema": 0}

    def fake_db_path():
        calls["db_path"] += 1
        return "/tmp/contests.db"

    def fake_init_schema(path):
        calls["init_schema"] += 1
        assert path == "/tmp/contests.db"
        return path

    class FakeConn:
        pass

    monkeypatch.setattr(update_contests.state, "contests_db_path", fake_db_path)
    monkeypatch.setattr(update_contests.contests, "init_schema", fake_init_schema)
    monkeypatch.setattr(update_contests, "ContestDatabase", _StubSchemaDb)
    monkeypatch.setattr(update_contests.sqlite3, "connect", lambda _p: FakeConn())
    monkeypatch.setattr(update_contests, "check_contests_for_completion", lambda _c, _s: None)

    update_contests.main()

    assert calls == {"db_path": 2, "init_schema": 1}


def test_main_happy_path(monkeypatch):
    called = {}
    sentinel = _settings()

    class FakeConn:
        pass

    def fake_check(_c, s):
        called.update(ok=True, settings=s)

    monkeypatch.setattr(update_contests, "load_runtime_settings", lambda: sentinel)
    monkeypatch.setattr(update_contests.sqlite3, "connect", lambda _p: FakeConn())
    monkeypatch.setattr(update_contests, "check_contests_for_completion", fake_check)
    monkeypatch.setenv("DFS_STATE_DIR", "/tmp")
    monkeypatch.setattr(update_contests.state, "contests_db_path", lambda: "/tmp/contests.db")
    monkeypatch.setattr(update_contests.contests, "init_schema", lambda _p: None)
    monkeypatch.setattr(update_contests, "ContestDatabase", _StubSchemaDb)

    update_contests.main()

    assert called["ok"] is True
    assert called["settings"] is sentinel


def test_main_handles_sqlite_error(monkeypatch):
    def boom(_path):
        raise sqlite3.Error("boom")

    monkeypatch.setattr(update_contests.sqlite3, "connect", boom)
    update_contests.main()


def test_main_handles_unexpected_error(monkeypatch):
    def boom(_path):
        raise RuntimeError("boom")

    monkeypatch.setattr(update_contests.sqlite3, "connect", boom)
    update_contests.main()


def test_main_help_exits_without_runtime(monkeypatch):
    def boom(_path):
        raise AssertionError("sqlite connect should not run for --help")

    monkeypatch.setattr(update_contests.sqlite3, "connect", boom)

    with pytest.raises(SystemExit) as exc:
        update_contests.main(["--help"])

    assert exc.value.code == 0


def test_module_main_executes(monkeypatch):
    def boom(_path):
        raise sqlite3.Error("boom")

    monkeypatch.setattr("sqlite3.connect", boom)
    existing = sys.modules.pop("dk_results.cli.update_contests", None)
    try:
        runpy.run_module("dk_results.cli.update_contests", run_name="__main__")
    finally:
        if existing is not None:
            sys.modules["dk_results.cli.update_contests"] = existing


def test_main_logs_unexpected_error_with_traceback(monkeypatch, caplog):
    def boom(_path):
        raise RuntimeError("boom")

    monkeypatch.setattr(update_contests.sqlite3, "connect", boom)
    with caplog.at_level(logging.ERROR):
        update_contests.main()

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    _assert_traceback_is(errors[0], RuntimeError)


def test_main_logs_sqlite_error_with_traceback_and_constant_message(monkeypatch, caplog):
    def boom(_path):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(update_contests.state, "contests_db_path", lambda: "unused.db")
    monkeypatch.setattr(update_contests.contests, "init_schema", boom)
    with caplog.at_level(logging.ERROR):
        update_contests.main()

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert [r.getMessage() for r in errors] == ["SQLite error"]
    _assert_traceback_is(errors[0], sqlite3.OperationalError)


def test_main_migrates_a_legacy_contests_table_to_have_completed_at(monkeypatch, tmp_path):
    db_path = tmp_path / "contests.db"
    legacy = sqlite3.connect(db_path)
    legacy.execute(
        'CREATE TABLE "contests" ("dk_id" INTEGER PRIMARY KEY, "sport" varchar(10) NOT NULL, '
        '"name" varchar(50) NOT NULL, "start_date" datetime NOT NULL, "draft_group" INTEGER NOT NULL, '
        '"total_prizes" INTEGER NOT NULL, "entries" INTEGER NOT NULL, "positions_paid" INTEGER, '
        '"entry_fee" INTEGER NOT NULL, "entry_count" INTEGER NOT NULL, "max_entry_count" INTEGER NOT NULL, '
        '"completed" INTEGER NOT NULL DEFAULT 0, "status" TEXT)'
    )
    legacy.commit()
    legacy.close()

    monkeypatch.setattr(update_contests.state, "contests_db_path", lambda: db_path)
    monkeypatch.setattr(update_contests.contests, "init_schema", lambda _p: None)
    monkeypatch.setattr(update_contests, "load_runtime_settings", lambda: _settings())
    monkeypatch.setattr(update_contests, "check_contests_for_completion", lambda _c, _s: None)

    update_contests.main()

    check = sqlite3.connect(db_path)
    try:
        columns = {row[1] for row in check.execute('PRAGMA table_info("contests")')}
    finally:
        check.close()
    assert "completed_at" in columns
