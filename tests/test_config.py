import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import dotenv.main
import pytest
import yaml

from dk_results import config
from dk_results.paths import repo_file

# PyYAML raises RecursionError from about 470 brackets under pytest (CPython 3.13); 1000 leaves a 2x margin.
_DEEP = 1000


def test_load_and_apply_settings_uses_process_env_then_dotenv_then_config(monkeypatch, tmp_path):
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "DFS_STATE_DIR=dotenv-state\nSPREADSHEET_ID=dotenv-sheet\nSHEET_GIDS_FILE=dotenv-gids.yaml\n",
        encoding="utf-8",
    )
    settings = SimpleNamespace(
        dfs_state_dir="config-state",
        spreadsheet_id="config-sheet",
        sheet_gids_file="config-gids.yaml",
        discord_notifications_enabled=True,
        contest_warning_minutes=30,
    )
    monkeypatch.setattr(config, "repo_file", lambda name: dotenv_file)
    monkeypatch.setattr(config, "load_settings", lambda: settings)
    monkeypatch.setenv("DFS_STATE_DIR", "process-state")
    monkeypatch.setenv("SHEET_GIDS_FILE", "")
    monkeypatch.delenv("SPREADSHEET_ID", raising=False)

    assert config.load_and_apply_settings() is settings

    assert config.os.environ["DFS_STATE_DIR"] == "process-state"
    assert config.os.environ["SPREADSHEET_ID"] == "dotenv-sheet"
    assert config.os.environ["SHEET_GIDS_FILE"] == "dotenv-gids.yaml"


def _runtime_env(monkeypatch, tmp_path, **env):
    """Point the bootstrap at an empty dotenv/config and set only the given env."""
    monkeypatch.setattr(config, "repo_file", lambda *parts: tmp_path.joinpath(*parts))
    for key in (
        "DFS_STATE_DIR",
        "SPREADSHEET_ID",
        "SHEET_GIDS_FILE",
        "DISCORD_NOTIFICATIONS_ENABLED",
        "CONTEST_WARNING_MINUTES",
        "CONTEST_WARNING_SCHEDULE_FILE",
        "DASHBOARD_BASE_URL",
        "DISCORD_BOT_TOKEN",
        "DISCORD_LOG_FILE",
        "DISCORD_CHANNEL_ID",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_load_runtime_settings_resolves_scalars_from_env_and_defaults(monkeypatch, tmp_path):
    _runtime_env(
        monkeypatch,
        tmp_path,
        SPREADSHEET_ID="sheet",
        DISCORD_NOTIFICATIONS_ENABLED="false",
        CONTEST_WARNING_MINUTES="40",
        DASHBOARD_BASE_URL="https://dashboard.example",
        DISCORD_BOT_TOKEN="tok",
        DISCORD_CHANNEL_ID="123",
    )

    settings = config.load_runtime_settings()

    assert (settings.spreadsheet_id, settings.discord_notifications_enabled) == ("sheet", False)
    assert (settings.contest_warning_minutes, settings.default_warning_schedule) == (40, [40])
    assert (settings.dashboard_base_url, settings.bot_token) == ("https://dashboard.example", "tok")
    assert (settings.discord_channel_id, settings.discord_log_file) == (123, None)
    assert (settings.sheet_gid_map, settings.warning_schedules) == ({}, {"default": [40]})


def test_load_runtime_settings_defaults_when_nothing_set(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)

    settings = config.load_runtime_settings()

    assert settings.discord_notifications_enabled is True
    assert settings.contest_warning_minutes == 25
    assert settings.bot_token is None
    assert settings.discord_channel_id is None


def test_load_runtime_settings_invalid_channel_id_is_none(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path, DISCORD_CHANNEL_ID="bad")

    assert config.load_runtime_settings().discord_channel_id is None


def test_load_runtime_settings_does_not_warn_about_deprecated_resolver(monkeypatch, tmp_path):
    import warnings

    _runtime_env(monkeypatch, tmp_path)

    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        config.load_runtime_settings()


def test_sheet_gid_map_default_file_absent_is_empty(monkeypatch, tmp_path):
    _runtime_env(monkeypatch, tmp_path)

    assert config.load_runtime_settings().sheet_gid_map == {}


def test_sheet_gid_map_keeps_only_str_to_int_entries(monkeypatch, tmp_path):
    path = tmp_path / "gids.yaml"
    path.write_text("NBA: 10\nbad: x\n42: 3\n")
    _runtime_env(monkeypatch, tmp_path, SHEET_GIDS_FILE=str(path))

    assert config.load_runtime_settings().sheet_gid_map == {"NBA": 10}


def test_sheet_gid_map_logs_loaded_count_and_skipped_entries(monkeypatch, tmp_path, caplog):
    path = tmp_path / "gids.yaml"
    path.write_text("NBA: 10\nbad: x\n")
    _runtime_env(monkeypatch, tmp_path, SHEET_GIDS_FILE=str(path))

    with caplog.at_level("DEBUG", logger=config.logger.name):
        config.load_runtime_settings()

    assert "Loaded 1 sheet gid entries from" in caplog.text
    assert "Skipping invalid gid entry 'bad' -> 'x'" in caplog.text


def test_sheet_gid_map_resolves_relative_path_against_repo(monkeypatch, tmp_path):
    (tmp_path / "gids.yaml").write_text("NBA: 7\n")
    _runtime_env(monkeypatch, tmp_path, SHEET_GIDS_FILE="gids.yaml")

    assert config.load_runtime_settings().sheet_gid_map == {"NBA": 7}


@pytest.mark.parametrize(
    "content",
    [None, "- 1\n", "bad: yaml: :", "!!bool foo", "!!timestamp abc", "[" * _DEEP],
    ids=["missing", "non-dict", "bad-yaml", "bool-tag", "timestamp-tag", "deep-nesting"],
)
def test_sheet_gid_map_missing_non_dict_or_invalid_yaml_is_empty(monkeypatch, tmp_path, content):
    path = tmp_path / "gids.yaml"
    if content is not None:
        path.write_text(content)
    _runtime_env(monkeypatch, tmp_path, SHEET_GIDS_FILE=str(path))

    assert config.load_runtime_settings().sheet_gid_map == {}


@pytest.mark.parametrize(
    "content", ["!!bool foo", "!!timestamp abc", "[" * _DEEP], ids=["bool-tag", "timestamp-tag", "deep-nesting"]
)
def test_yaml_loader_internal_errors_log_failed_to_load(monkeypatch, tmp_path, caplog, content):
    # Explicit-tag and deep-nesting YAML raise KeyError, AttributeError and RecursionError.
    path = tmp_path / "gids.yaml"
    path.write_text(content)
    _runtime_env(monkeypatch, tmp_path, SHEET_GIDS_FILE=str(path))
    # Pin the capture level: the INFO "not found" line otherwise depends on logger state left by other tests.
    caplog.set_level("INFO", logger="dk_results.config")

    assert config.load_runtime_settings().sheet_gid_map == {}
    assert caplog.messages == [
        f"Failed to load Sheet gid map from {path}",
        f"Warning schedules not found at {tmp_path / 'contest_warning_schedules.yaml'}.",
    ]


def test_warning_schedules_normalize_and_drop_invalid_entries(monkeypatch, tmp_path, caplog):
    path = tmp_path / "sched.yaml"
    path.write_text(yaml.safe_dump({"default": [25, "bad", -5, 25], "NBA": [60, 30, 30], "NFL": "oops"}))
    _runtime_env(monkeypatch, tmp_path, CONTEST_WARNING_SCHEDULE_FILE=str(path))

    with caplog.at_level("WARNING"):
        schedules = config.load_runtime_settings().warning_schedules

    assert schedules["default"] == [25]
    assert schedules["nba"] == [30, 60]
    assert "nfl" not in schedules
    assert "warning schedule" in caplog.text.lower()


def test_warning_schedules_invalid_keys_and_missing_default(monkeypatch, tmp_path):
    path = tmp_path / "sched.yaml"
    path.write_text('"": [5]\n1: [10]\nNBA: [10, -1, "bad"]\n')
    _runtime_env(monkeypatch, tmp_path, CONTEST_WARNING_SCHEDULE_FILE=str(path), CONTEST_WARNING_MINUTES="30")

    schedules = config.load_runtime_settings().warning_schedules

    assert schedules == {"nba": [10], "default": [30]}


@pytest.mark.parametrize(
    "content",
    [None, "- 1\n", "bad: yaml: :", "!!bool foo", "!!timestamp abc", "[" * _DEEP],
    ids=["missing", "non-dict", "bad-yaml", "bool-tag", "timestamp-tag", "deep-nesting"],
)
def test_warning_schedules_missing_non_dict_or_invalid_yaml_use_default(monkeypatch, tmp_path, content):
    path = tmp_path / "sched.yaml"
    if content is not None:
        path.write_text(content)
    _runtime_env(monkeypatch, tmp_path, CONTEST_WARNING_SCHEDULE_FILE=str(path))

    assert config.load_runtime_settings().warning_schedules == {"default": [25]}


_SETTINGS_ENV_KEYS = tuple(
    field.metadata["env"] for field in dataclasses.fields(config.ResolvedSettings) if "env" in field.metadata
)


def _clear_settings_env(monkeypatch):
    for key in _SETTINGS_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_load_settings_defaults_without_env_or_config(monkeypatch, tmp_path):
    _clear_settings_env(monkeypatch)
    monkeypatch.setattr(config, "repo_file", lambda name: tmp_path / "missing.json")

    assert config.load_settings() == config.ResolvedSettings(
        spreadsheet_id=None,
        dfs_state_dir=None,
        sheet_gids_file="sheet_gids.yaml",
        discord_notifications_enabled=True,
        contest_warning_minutes=25,
    )


def test_load_settings_reads_config_json(monkeypatch, tmp_path):
    _clear_settings_env(monkeypatch)
    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps(
            {
                "spreadsheet_id": "cfg-sheet",
                "dfs_state_dir": "cfg-state",
                "sheet_gids_file": "cfg-gids.yaml",
                "discord_notifications_enabled": False,
                "contest_warning_minutes": 40,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "repo_file", lambda name: config_file)

    settings = config.load_settings()

    assert settings.spreadsheet_id == "cfg-sheet"
    assert settings.dfs_state_dir == "cfg-state"
    assert settings.sheet_gids_file == "cfg-gids.yaml"
    assert settings.discord_notifications_enabled is False
    assert settings.contest_warning_minutes == 40


def test_load_settings_env_overrides_config_and_parses(monkeypatch, tmp_path):
    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps(
            {
                "spreadsheet_id": "cfg-sheet",
                "dfs_state_dir": "cfg-state",
                "sheet_gids_file": "cfg-gids.yaml",
                "discord_notifications_enabled": True,
                "contest_warning_minutes": 40,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "repo_file", lambda name: config_file)
    monkeypatch.setenv("SPREADSHEET_ID", "env-sheet")
    monkeypatch.setenv("DFS_STATE_DIR", "env-state")
    monkeypatch.setenv("SHEET_GIDS_FILE", "env-gids.yaml")
    monkeypatch.setenv("DISCORD_NOTIFICATIONS_ENABLED", "false")
    monkeypatch.setenv("CONTEST_WARNING_MINUTES", "30")

    settings = config.load_settings()

    assert settings.spreadsheet_id == "env-sheet"
    assert settings.dfs_state_dir == "env-state"
    assert settings.sheet_gids_file == "env-gids.yaml"
    assert settings.discord_notifications_enabled is False
    assert settings.contest_warning_minutes == 30


def test_replay_gif_is_off_until_set(monkeypatch):
    for name in ("REPLAY_GIF_ENABLED", "REPLAY_GIF_DIR", "REPLAY_GIF_NODE"):
        monkeypatch.delenv(name, raising=False)
    off = config.load_settings()
    assert (off.replay_gif_enabled, off.replay_gif_dir, off.replay_gif_node) == (False, None, "node")

    monkeypatch.setenv("REPLAY_GIF_ENABLED", "1")
    monkeypatch.setenv("REPLAY_GIF_DIR", "/opt/gif")
    monkeypatch.setenv("REPLAY_GIF_NODE", "/opt/node")
    on = config.load_settings()
    assert (on.replay_gif_enabled, on.replay_gif_dir, on.replay_gif_node) == (True, "/opt/gif", "/opt/node")


def test_the_checkout_dotenv_is_never_read_by_tests(monkeypatch):
    """Guard for the ``_isolated_environment`` fixture: many tests run the real bootstrap."""
    read: list[Path] = []

    class RecordingDotEnv(dotenv.main.DotEnv):
        def __init__(self, dotenv_path, *args, **kwargs):
            read.append(Path(dotenv_path))
            super().__init__(dotenv_path, *args, **kwargs)

    monkeypatch.setattr(dotenv.main, "DotEnv", RecordingDotEnv)

    config.load_and_apply_settings()

    assert repo_file(".env") not in read


def test_stat_line_extras_are_on_until_turned_off(monkeypatch):
    monkeypatch.delenv("STAT_LINE_EXTRAS_ENABLED", raising=False)
    assert config.load_settings().stat_line_extras_enabled is True

    monkeypatch.setenv("STAT_LINE_EXTRAS_ENABLED", "false")
    assert config.load_settings().stat_line_extras_enabled is False
