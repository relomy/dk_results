import datetime
import logging
import sys

import pytest
from dfs_common.discord import WebhookSender
from requests.cookies import RequestsCookieJar

import dk_results.cli.find_new_double_ups as find_mod
from dk_results.cli.find_new_double_ups import (
    _format_new_double_ups_log,
    _init_runtime,
    parse_args,
    process_sport,
    send_discord_notification,
    set_quiet_verbosity,
)
from dk_results.domain.contest import Contest
from dk_results.domain.sport import NFLSport, Sport
from dk_results.persistence.contestdatabase import ContestDatabase


class FakeBot(WebhookSender):
    """WebhookSender that records messages instead of posting them."""

    def __init__(self) -> None:
        super().__init__("https://example.test/hook")
        self.sent: list[str] = []

    def send_message(self, message: str) -> None:
        self.sent.append(message)


def test_find_new_double_ups_exposes_webhook_sender():
    assert find_mod.WebhookSender is WebhookSender


def test_init_runtime_keeps_existing_loggers(monkeypatch):
    calls = {"configure_logging": 0}

    monkeypatch.setattr(
        "dk_results.cli.find_new_double_ups.configure_logging",
        lambda: calls.__setitem__("configure_logging", calls["configure_logging"] + 1),
    )

    _init_runtime()

    assert calls["configure_logging"] == 1


def test_process_sport_syncs_draft_group_start_dates(monkeypatch):
    contest = {
        "sd": "1706781000000",
        "n": "Test Contest",
        "id": 101,
        "dg": 111,
        "po": 1000,
        "m": 200,
        "a": 10,
        "ec": 0,
        "mec": 1,
        "attr": {"IsDoubleUp": True, "IsGuaranteed": True},
        "gameType": "Classic",
        "gameTypeId": 1,
    }
    draft_groups = [
        {
            "DraftGroupId": 111,
            "StartDateEst": "2024-02-01T12:30:00.000-05:00",
        },
        {
            "DraftGroupId": 222,
            "StartDateEst": "2024-02-02T13:00:00.000-05:00",
        },
        {
            "DraftGroupId": 333,
            "StartDateEst": "2024-02-03T14:00:00.000-05:00",
        },
    ]

    def fake_get_dk_lobby(_sport, _url, **_kwargs):
        response = {"DraftGroups": draft_groups}
        return [contest], [111, 222], response

    class FakeDB(ContestDatabase):
        def __init__(self) -> None:
            super().__init__(":memory:")
            self.start_map: dict[int, datetime.datetime] | None = None

        def ensure_schema(self) -> None:
            return None

        def sync_draft_group_start_dates(self, draft_group_start_dates: dict[int, datetime.datetime]) -> int:
            self.start_map = draft_group_start_dates
            return 1

        def compare_contests(self, contests: list[Contest]) -> list[int]:
            return [c.id for c in contests]

        def insert_contests(self, contests: list[Contest]) -> None:
            return None

    monkeypatch.setattr("dk_results.cli.find_new_double_ups.get_dk_lobby", fake_get_dk_lobby)
    db = FakeDB()

    process_sport("NFL", {"NFL": NFLSport}, db, None)

    assert db.start_map == {
        111: datetime.datetime(2024, 2, 1, 12, 30),
        222: datetime.datetime(2024, 2, 2, 13, 0),
    }


def test_process_sport_logs_nothing_when_no_start_dates_need_updating(monkeypatch, caplog):
    contest = {
        "sd": "1706781000000",
        "n": "Test Contest",
        "id": 101,
        "dg": 111,
        "po": 1000,
        "m": 200,
        "a": 10,
        "ec": 0,
        "mec": 1,
        "attr": {"IsDoubleUp": True, "IsGuaranteed": True},
        "gameType": "Classic",
        "gameTypeId": 1,
    }
    draft_groups = [{"DraftGroupId": 111, "StartDateEst": "2024-02-01T12:30:00.000-05:00"}]

    class FakeDB(ContestDatabase):
        def __init__(self) -> None:
            super().__init__(":memory:")

        def ensure_schema(self) -> None:
            return None

        def sync_draft_group_start_dates(self, draft_group_start_dates: dict[int, datetime.datetime]) -> int:
            return 0

        def compare_contests(self, contests: list[Contest]) -> list[int]:
            return []

        def insert_contests(self, contests: list[Contest]) -> None:
            return None

    monkeypatch.setattr(
        "dk_results.cli.find_new_double_ups.get_dk_lobby",
        lambda _sport, _url, **_kwargs: ([contest], [111], {"DraftGroups": draft_groups}),
    )

    with caplog.at_level(logging.DEBUG):
        process_sport("NFL", {"NFL": NFLSport}, FakeDB(), None)

    assert not any("start_date" in m for m in caplog.messages)


def _contest_payload(dk_id: int):
    return {
        "sd": "1700000000000",
        "n": "Contest",
        "id": dk_id,
        "dg": 10,
        "po": 0,
        "m": 200,
        "a": 10,
        "ec": 0,
        "mec": 1,
        "attr": {"IsDoubleUp": True, "IsGuaranteed": True},
        "gameType": "Classic",
        "gameTypeId": 1,
    }


def test_send_discord_notification_no_bot():
    contest = Contest.from_lobby(_contest_payload(1), "NBA")
    send_discord_notification(None, "NBA", [contest])


def test_send_discord_notification_formats_message():
    bot = FakeBot()
    contest = Contest.from_lobby(_contest_payload(1), "NBA")
    send_discord_notification(bot, "NBA", [contest])
    assert len(bot.sent) == 1
    assert bot.sent[0].startswith(":basketball: New double-up found: 🏀 NBA — Contest\n")
    assert bot.sent[0].endswith("<@&1034206287153594470>")


def test_send_discord_notification_gates_unmapped_sport():
    """A sport absent from the role map gets no double-up announcement at all."""

    bot = FakeBot()
    contest = Contest.from_lobby(_contest_payload(1), "MLB")
    send_discord_notification(bot, "MLB", [contest])
    assert bot.sent == []


def test_set_quiet_verbosity():
    set_quiet_verbosity()


def test_format_new_double_ups_log():
    contests = [Contest.from_lobby(_contest_payload(1), "NBA")]
    msg = _format_new_double_ups_log(contests)
    assert "New dub found!" in msg


def test_format_new_double_ups_log_text_is_exact():
    contests = [
        Contest.from_lobby(_contest_payload(1), "NBA"),
        Contest.from_lobby(_contest_payload(2), "NBA"),
    ]
    assert _format_new_double_ups_log(contests) == (
        "New dub found! [2023-11-14] Name: Contest ID: 1 Entry Fee: 10 Entries: 200\n"
        "New dub found! [2023-11-14] Name: Contest ID: 2 Entry Fee: 10 Entries: 200"
    )
    assert _format_new_double_ups_log([]) == ""


def test_process_sport_invalid_name(monkeypatch):
    db = ContestDatabase(":memory:")
    try:
        with pytest.raises(Exception, match="Could not find matching Sport subclass"):
            process_sport("BAD", {}, db, None)
    finally:
        db.close()


def test_process_sport_sends_notification(monkeypatch):
    contest = _contest_payload(1)
    draft_groups = [10]

    def fake_get_dk_lobby(_sport, _url, **_kwargs):
        response = {
            "DraftGroups": [
                {
                    "DraftGroupId": 10,
                    "StartDateEst": "2024-02-01T12:30:00.000-05:00",
                }
            ]
        }
        return [contest], draft_groups, response

    class FakeDB(ContestDatabase):
        def __init__(self) -> None:
            super().__init__(":memory:")
            self.inserted: list[Contest] = []

        def ensure_schema(self) -> None:
            return None

        def sync_draft_group_start_dates(self, draft_group_start_dates: dict[int, datetime.datetime]) -> int:
            return 0

        def compare_contests(self, contests: list[Contest]) -> list[int]:
            return [1]

        def insert_contests(self, contests: list[Contest]) -> None:
            self.inserted.extend(contests)

    monkeypatch.setattr("dk_results.cli.find_new_double_ups.get_dk_lobby", fake_get_dk_lobby)

    class DummySport(Sport):
        name = "NBA"
        dub_min_entry_fee = 5
        dub_min_entries = 125

    db = FakeDB()
    bot = FakeBot()
    monkeypatch.setenv("DFS_STATE_DIR", "/tmp")

    process_sport("NBA", {"NBA": DummySport}, db, bot)

    assert db.inserted
    assert bot.sent


def test_parse_args_parses_sport_and_quiet(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "-s", "NFL", "-q"])
    args = parse_args({"NFL": NFLSport})
    assert args.sport == ["NFL"]
    assert args.quiet is True


def test_main_executes_with_fakes(monkeypatch, tmp_path):
    monkeypatch.setattr("dk_results.cli.find_new_double_ups._load_lobby_cookies", RequestsCookieJar)

    class FakeDB:
        def __init__(self, *_a, **_k):
            pass

        def ensure_schema(self):
            return None

        def sync_draft_group_start_dates(self, *_a, **_k):
            return 0

        def compare_contests(self, *_a, **_k):
            return []

        def insert_contests(self, *_a, **_k):
            return None

        def close(self):
            return None

    class FakeResp:
        def json(self):
            return {"Contests": [], "DraftGroups": []}

    monkeypatch.setattr("dk_results.cli.find_new_double_ups.ContestDatabase", FakeDB)
    monkeypatch.setattr("requests.get", lambda *_a, **_k: FakeResp())
    monkeypatch.setenv("DISCORD_WEBHOOK", "")
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["prog", "-s", "NFL"])

    find_mod.main()


def test_main_with_webhook_and_quiet(monkeypatch, tmp_path):
    monkeypatch.setattr("dk_results.cli.find_new_double_ups._load_lobby_cookies", RequestsCookieJar)

    class FakeDB:
        def __init__(self, *_a, **_k):
            pass

        def ensure_schema(self):
            return None

        def sync_draft_group_start_dates(self, *_a, **_k):
            return 0

        def compare_contests(self, *_a, **_k):
            return []

        def insert_contests(self, *_a, **_k):
            return None

        def close(self):
            return None

    class FakeResp:
        def json(self):
            return {"Contests": [], "DraftGroups": []}

    monkeypatch.setattr("dk_results.cli.find_new_double_ups.ContestDatabase", FakeDB)
    monkeypatch.setattr("requests.get", lambda *_a, **_k: FakeResp())
    monkeypatch.setenv("DISCORD_WEBHOOK", "https://example.test/hook")
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["prog", "-s", "NFL", "-q"])

    find_mod.main()


def test_main_resolves_db_path_once(monkeypatch):
    monkeypatch.setattr("dk_results.cli.find_new_double_ups._load_lobby_cookies", RequestsCookieJar)

    class FakeDB:
        def __init__(self, *_a, **_k):
            pass

        def ensure_schema(self):
            return None

        def sync_draft_group_start_dates(self, *_a, **_k):
            return 0

        def compare_contests(self, *_a, **_k):
            return []

        def close(self):
            return None

    class FakeResp:
        def json(self):
            return {"Contests": [], "DraftGroups": []}

    calls = {"contests_db_path": 0}

    def fake_contests_db_path():
        calls["contests_db_path"] += 1
        return "/tmp/contests.db"

    monkeypatch.setattr("dk_results.cli.find_new_double_ups.ContestDatabase", FakeDB)
    monkeypatch.setattr("requests.get", lambda *_a, **_k: FakeResp())
    monkeypatch.setattr("dk_results.cli.find_new_double_ups.state.contests_db_path", fake_contests_db_path)
    monkeypatch.setenv("DISCORD_WEBHOOK", "")
    monkeypatch.setattr(sys, "argv", ["prog", "-s", "NFL"])

    find_mod.main()

    assert calls == {"contests_db_path": 1}


def test_process_sport_adds_double_up_when_another_contest_has_null_flags(monkeypatch):
    qualifying = {**_contest_payload(1), "dg": 111}
    null_flags = {
        **_contest_payload(2),
        "dg": 111,
        "attr": {"IsDoubleUp": None, "IsGuaranteed": None, "IsStarred": None},
    }
    inserted: list[int] = []

    class FakeDB(ContestDatabase):
        def __init__(self) -> None:
            super().__init__(":memory:")

        def ensure_schema(self) -> None:
            return None

        def compare_contests(self, contests: list[Contest]) -> list[int]:
            return [c.id for c in contests]

        def insert_contests(self, contests: list[Contest]) -> None:
            inserted.extend(c.id for c in contests)

    monkeypatch.setattr(
        "dk_results.cli.find_new_double_ups.get_dk_lobby",
        lambda _sport, _url, **_kwargs: ([null_flags, qualifying], [111], {"DraftGroups": []}),
    )

    process_sport("NFL", {"NFL": NFLSport}, FakeDB(), None)

    assert inserted == [1]
