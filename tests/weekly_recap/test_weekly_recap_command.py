"""The command: which week and contests it reads, sending once, and where it may send."""

import datetime
import logging
import shutil
import sqlite3
from pathlib import Path

import pytest
import requests
from dfs_common.discord import WebhookSendError

from dk_results.cli import weekly_recap
from dk_results.persistence.contestdatabase import ContestDatabase

# Tuesday noon UTC: the week ending Monday 2027-01-11 has just closed.
NOW = datetime.datetime(2027, 1, 12, 12, tzinfo=datetime.UTC)


class Sender:
    def __init__(self, error: Exception | None = None) -> None:
        self.sent: list[list[dict]] = []
        self.error = error

    def send_components(self, components: list[dict]) -> None:
        if self.error:
            raise self.error
        self.sent.append(components)


class Recap:
    """A contest database, standings directory and group file, and the command run against them."""

    def __init__(self, root: Path, standings, others) -> None:
        self.db_path = root / "contests.db"
        self.contest_dir = root / "contests"
        self.contest_dir.mkdir()
        self.group_path = root / "recap_group.yaml"
        self.group_path.write_text("- ana_test\n- username: bo_test\n  name: Bo\n")
        self._standings, self._others = standings, others
        database = ContestDatabase(str(self.db_path))
        database.ensure_schema()
        database.close()

    def add(self, dk_id: int, start: str, *, status="COMPLETED", remaining="0", prizes=20, friend="ana_test"):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, "
                "positions_paid, entry_fee, entry_count, max_entry_count, status) "
                "VALUES (?, 'NBA', 'NBA Double Up', ?, 1, ?, 4, 2, 5, 4, 1, ?)",
                (dk_id, start, prizes, status),
            )
        entries = [(friend, 99, f"PG Alpha {dk_id}"), *self._others(3, 10)]
        rows = self._standings(entries, (), remaining)
        text = "\n".join(",".join(row) for row in rows)
        (self.contest_dir / f"contest-standings-{dk_id}.csv").write_text(text, encoding="utf-8")

    def run(self, *argv: str, sender=None, now=NOW) -> int:
        return weekly_recap.main(
            list(argv),
            sender=sender,
            now=now,
            group_path=self.group_path,
            db_path=self.db_path,
            contest_dir=self.contest_dir,
        )

    def sent_weeks(self) -> list[str]:
        with sqlite3.connect(self.db_path) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='weekly_recaps'").fetchone():
                return []
            return [row[0] for row in conn.execute("SELECT week_ending FROM weekly_recaps")]


@pytest.fixture
def recap(tmp_path, standings, others, monkeypatch):
    monkeypatch.setenv("DISCORD_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setenv("DISCORD_RECAP_WEBHOOK", "")
    return Recap(tmp_path, standings, others)


@pytest.fixture
def posts(monkeypatch):
    """Every request that would have left the machine."""
    made: list[tuple[str, dict]] = []

    def post(url, *, json, timeout):
        made.append((url, json))
        response = requests.Response()
        response.status_code = 200
        return response

    monkeypatch.setattr(requests, "post", post)
    return made


def _logged(caplog, level: int = logging.INFO) -> list[tuple[str, str]]:
    return [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.levelno >= level and record.name.startswith("dk_results")
    ]


def test_the_week_runs_from_tuesday_to_monday(recap, capsys):
    recap.add(1, "2027-01-04 23:59:00")  # the Monday before
    recap.add(2, "2027-01-05 00:00:00")
    recap.add(3, "2027-01-11 23:59:00")
    recap.add(4, "2027-01-12 00:00:00")  # the Tuesday after

    assert recap.run("--dry-run") == 0

    assert capsys.readouterr().out.startswith(
        "📋 **Jan 5 \u2013 Jan 11:** The crew cashed **2 of 2**. All **2** got back more than the entry.\n"
    )


def test_a_run_on_monday_covers_the_week_before(recap, capsys):
    recap.add(1, "2027-01-04 19:00:00")

    # 01:00 UTC on Tuesday is still Monday the 11th in New York.
    assert recap.run("--dry-run", now=datetime.datetime(2027, 1, 12, 1, tzinfo=datetime.UTC)) == 0

    assert "Dec 29 \u2013 Jan 4:**" in capsys.readouterr().out


def test_week_ending_picks_an_earlier_week(recap, capsys):
    recap.add(1, "2027-01-04 19:00:00")

    assert recap.run("--dry-run", "--week-ending", "2027-01-04") == 0

    assert "Dec 29 \u2013 Jan 4:**" in capsys.readouterr().out


@pytest.mark.parametrize("date", ["2027-01-05", "2027-01-18", "soon"])
def test_week_ending_must_be_a_monday_that_has_passed(recap, date):
    with pytest.raises(SystemExit) as stopped:
        recap.run("--week-ending", date)

    assert stopped.value.code == 2


@pytest.mark.parametrize(
    "unusable",
    [{"status": "LIVE"}, {"status": "CANCELLED"}, {"remaining": "12"}, {"prizes": 25}],
    ids=["still-live", "cancelled", "saved-before-the-end", "not-a-double-up"],
)
def test_only_finished_double_ups_with_final_standings_count(recap, capsys, unusable):
    recap.add(1, "2027-01-06 19:00:00")
    recap.add(2, "2027-01-07 19:00:00", **unusable)

    assert recap.run("--dry-run") == 0

    assert capsys.readouterr().out.startswith(
        "📋 **Jan 5 \u2013 Jan 11:** The crew cashed **1 of 1**. It got back more than the entry.\n"
    )


def test_a_week_is_sent_once(recap):
    recap.add(1, "2027-01-06 19:00:00")
    sender = Sender()

    assert recap.run(sender=sender) == 0
    assert recap.run(sender=sender) == 0

    assert len(sender.sent) == 1
    assert recap.sent_weeks() == ["2027-01-11"]


def test_a_failed_send_exits_non_zero_and_can_be_retried(recap, caplog):
    recap.add(1, "2027-01-06 19:00:00")

    assert recap.run(sender=Sender(WebhookSendError("https://discord.com/api/webhooks/1/secret"))) == 1

    assert recap.sent_weeks() == []
    assert _logged(caplog, logging.ERROR) == [
        ("ERROR", "weekly_recap week_ending=2027-01-11 send failed; run it again to retry")
    ]
    assert "secret" not in caplog.text
    assert recap.run(sender=Sender()) == 0
    assert recap.sent_weeks() == ["2027-01-11"]


def test_it_posts_to_the_recap_webhook(recap, posts, monkeypatch):
    recap.add(1, "2027-01-06 19:00:00")
    monkeypatch.setenv("DISCORD_RECAP_WEBHOOK", "https://discord.test/recap")

    assert recap.run() == 0

    [(url, payload)] = posts
    assert url == "https://discord.test/recap?with_components=true&wait=true"
    assert [component["type"] for component in payload["components"]] == [10, 17]


def test_a_missing_webhook_never_falls_back(recap, posts, monkeypatch, caplog):
    recap.add(1, "2027-01-06 19:00:00")
    monkeypatch.setenv("DISCORD_WEBHOOK", "https://discord.test/everyone")

    assert recap.run() == 0

    assert posts == []
    assert recap.sent_weeks() == []
    assert _logged(caplog, logging.WARNING) == [("WARNING", "weekly_recap not sent: DISCORD_RECAP_WEBHOOK is not set")]


def test_notifications_off_silences_it(recap, posts, monkeypatch):
    recap.add(1, "2027-01-06 19:00:00")
    monkeypatch.setenv("DISCORD_RECAP_WEBHOOK", "https://discord.test/recap")
    monkeypatch.setenv("DISCORD_NOTIFICATIONS_ENABLED", "off")

    assert recap.run() == 0

    assert posts == []


def test_a_dry_run_sends_and_records_nothing(recap, posts, monkeypatch, capsys):
    recap.add(1, "2027-01-06 19:00:00")
    monkeypatch.setenv("DISCORD_RECAP_WEBHOOK", "https://discord.test/recap")
    before = recap.db_path.read_bytes()

    assert recap.run("--dry-run") == 0

    assert "Week awards" in capsys.readouterr().out
    assert posts == []
    assert recap.db_path.read_bytes() == before


@pytest.mark.parametrize("group", [None, "", "[]", "not: a list", "- [1]"])
def test_no_group_sends_nothing(recap, group):
    recap.add(1, "2027-01-06 19:00:00")
    if group is None:
        recap.group_path.unlink()
    else:
        recap.group_path.write_text(group)
    sender = Sender()

    assert recap.run(sender=sender) == 0

    assert sender.sent == []


def test_a_week_without_the_group_sends_nothing(recap):
    recap.add(1, "2027-01-06 19:00:00", friend="stranger")
    sender = Sender()

    assert recap.run(sender=sender) == 0

    assert (sender.sent, recap.sent_weeks()) == ([], [])


def test_display_names_over_the_limit_fall_back_to_the_username(recap, capsys):
    recap.add(1, "2027-01-06 19:00:00", friend="bo_test")
    recap.group_path.write_text(f"- username: bo_test\n  name: {'W' * 41}\n")

    assert recap.run("--dry-run") == 0

    assert "bo\\_test" in capsys.readouterr().out


def test_a_missing_database_fails(recap):
    shutil.rmtree(recap.contest_dir)
    recap.db_path.unlink()

    assert recap.run("--dry-run") == 1


@pytest.mark.parametrize(
    ("unusable", "reason"),
    [({"remaining": "12"}, "saved standings not final"), ({"prizes": 25}, "not a double-up payout")],
)
def test_a_left_out_contest_is_logged(recap, caplog, unusable, reason):
    recap.add(2, "2027-01-07 19:00:00", **unusable)
    caplog.set_level(logging.INFO)

    assert recap.run("--dry-run") == 0

    assert ("INFO", f"weekly_recap contest_id=2 skipped: {reason}") in _logged(caplog)
