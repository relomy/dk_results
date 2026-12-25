import datetime
import logging
import sqlite3
from dataclasses import dataclass

import pytest

from dk_results.notifications import bonus_announcements
from dk_results.notifications.bonus_announcements import announce_vip_bonuses

NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)


class _Sender:
    def __init__(self):
        self.messages: list[str] = []
        self.raise_error = False

    def send_message(self, message: str) -> None:
        if self.raise_error:
            raise RuntimeError("send failed")
        self.messages.append(message)


def _build_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    bonus_announcements._SqliteBonusStateStore(conn).create_table()
    return conn


@pytest.fixture
def conn():
    connection = _build_conn()
    try:
        yield connection
    finally:
        connection.close()


@dataclass
class _StateStore:
    old_count: int = 0
    updated: bool = True
    ensured: bool = False
    committed: bool = False
    compare_and_set_args: tuple[int, int] | None = None

    def create_table(self) -> None:
        pass

    def load_count(self, key: bonus_announcements._BonusKey) -> int:
        return self.old_count

    def ensure_row(self, key: bonus_announcements._BonusKey, now: datetime.datetime) -> None:
        self.ensured = True

    def compare_and_set(
        self, key: bonus_announcements._BonusKey, old_count: int, new_count: int, now: datetime.datetime
    ) -> bool:
        self.compare_and_set_args = (old_count, new_count)
        return self.updated

    def commit(self) -> None:
        self.committed = True


def test_announce_vip_bonuses_skips_empty_lineups(conn):
    sender = _Sender()
    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="GOLF",
        contest_id=123,
        vip_lineups=[],
        sender=sender,
    )
    assert sent == 0
    assert sender.messages == []


def test_announce_candidate_uses_internal_state_store_seam():
    candidate = bonus_announcements.BonusCandidate(
        display_name="Rory McIlroy",
        normalized_player_name="Rory McIlroy",
        bonus_code="EAG",
        new_count=3,
        max_ownership=0.347,
        vip_users=["amy"],
    )
    sender = _Sender()
    state_store = _StateStore(old_count=1)

    result = bonus_announcements._announce_candidate(
        now=NOW,
        state_store=state_store,
        sender=sender,
        sport="GOLF",
        contest_id=777,
        candidate=candidate,
    )

    assert result.persisted_announcements == 2
    assert result.webhook_messages == 2
    assert state_store.ensured is True
    assert state_store.committed is True
    assert state_store.compare_and_set_args == (1, 3)
    assert len(sender.messages) == 2


def test_bonus_announcement_shows_vip_names_literally(conn):
    sender = _Sender()
    players = [{"name": "Rory McIlroy", "stats": "1 EAG", "ownership": 0.347}]
    vip_lineups = [{"user": name, "players": players} for name in ("a_x", "b_y")]

    announce_vip_bonuses(now=NOW, conn=conn, sport="GOLF", contest_id=777, vip_lineups=vip_lineups, sender=sender)

    assert sender.messages == [r"⛳ GOLF — Rory McIlroy (34.7%) recorded an eagle (+8 pts) (VIPs: a\_x, b\_y)"]


def test_announce_vip_bonuses_first_run_insert_and_update(conn):
    sender = _Sender()
    vip_lineups = [
        {
            "user": "zeta",
            "players": [
                {"name": "Rory McIlroy", "stats": "22 PAR, 1 EAG", "ownership": 0.347},
            ],
        }
    ]

    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="GOLF",
        contest_id=777,
        vip_lineups=vip_lineups,
        sender=sender,
    )

    assert sent == 1
    assert sender.messages[0] == "⛳ GOLF — Rory McIlroy (34.7%) recorded an eagle (+8 pts) (VIPs: zeta)"
    row = conn.execute(
        """
        SELECT last_announced_count
        FROM bonus_announcements
        WHERE contest_id=? AND sport=? AND normalized_player_name=? AND bonus_code=?
        """,
        (777, "GOLF", "Rory McIlroy", "EAG"),
    ).fetchone()
    assert row == (1,)


def test_announce_vip_bonuses_increments_one_message_per_count(conn):
    sender = _Sender()
    conn.execute(
        """
        INSERT INTO bonus_announcements (contest_id, sport, normalized_player_name, bonus_code, last_announced_count)
        VALUES (?, ?, ?, ?, ?)
        """,
        (777, "GOLF", "Rory McIlroy", "EAG", 1),
    )
    conn.commit()
    vip_lineups = [
        {
            "user": "zeta",
            "players": [
                {"name": "Rory McIlroy", "stats": "22 PAR, 3 EAG", "ownership": 0.347},
            ],
        }
    ]

    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="GOLF",
        contest_id=777,
        vip_lineups=vip_lineups,
        sender=sender,
    )

    assert sent == 2
    assert sender.messages == [
        "⛳ GOLF — Rory McIlroy (34.7%) recorded an eagle (+8 pts, 16 total bonus pts) (VIPs: zeta)",
        "⛳ GOLF — Rory McIlroy (34.7%) recorded an eagle (+8 pts, 24 total bonus pts) (VIPs: zeta)",
    ]
    row = conn.execute(
        """
        SELECT last_announced_count
        FROM bonus_announcements
        WHERE contest_id=? AND sport=? AND normalized_player_name=? AND bonus_code=?
        """,
        (777, "GOLF", "Rory McIlroy", "EAG"),
    ).fetchone()
    assert row == (3,)


def test_announce_vip_bonuses_sorts_and_caps_vip_names(conn):
    sender = _Sender()
    vip_lineups = []
    for vip_name in ["zoe", "amy", "mike", "beth", "carl", "dana"]:
        vip_lineups.append(
            {
                "user": vip_name,
                "players": [{"name": "Rory McIlroy", "stats": "2 EAG"}],
            }
        )

    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="GOLF",
        contest_id=555,
        vip_lineups=vip_lineups,
        sender=sender,
    )
    assert sent == 2
    assert sender.messages
    assert "VIPs: amy, beth, carl, dana, mike +1 more" in sender.messages[0]


def test_announce_vip_bonuses_uses_deterministic_canonical_display_name(conn):
    sender = _Sender()
    vip_lineups = [
        {
            "user": "amy",
            "players": [{"name": "José Alvarado", "stats": "1 EAG", "ownership": 0.101}],
        },
        {
            "user": "beth",
            "players": [{"name": "Jose Alvarado", "stats": "1 EAG", "ownership": 0.203}],
        },
    ]

    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="GOLF",
        contest_id=556,
        vip_lineups=vip_lineups,
        sender=sender,
    )

    assert sent == 1
    assert sender.messages
    assert "Jose Alvarado (20.3%)" in sender.messages[0]


def test_announce_vip_bonuses_nba_binary_points_message(conn):
    sender = _Sender()
    vip_lineups = [
        {
            "user": "amy",
            "players": [
                {
                    "name": "Nikola Jokic",
                    "stats": "10 REB, 12 AST, 28 PTS, 1 TDbl",
                    "ownership": 0.347,
                }
            ],
        }
    ]
    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="NBA",
        contest_id=1001,
        vip_lineups=vip_lineups,
        sender=sender,
    )

    assert sent == 1
    assert sender.messages == ["🏀 NBA — Nikola Jokic (34.7%) achieved a triple-double (+3 pts) (VIPs: amy)"]


def test_announce_vip_bonuses_webhook_failure_does_not_update_db(conn):
    sender = _Sender()
    sender.raise_error = True
    vip_lineups = [
        {
            "user": "amy",
            "players": [{"name": "Rory McIlroy", "stats": "1 EAG"}],
        }
    ]

    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="GOLF",
        contest_id=888,
        vip_lineups=vip_lineups,
        sender=sender,
    )
    assert sent == 0
    row = conn.execute(
        """
        SELECT last_announced_count
        FROM bonus_announcements
        WHERE contest_id=? AND sport=? AND normalized_player_name=? AND bonus_code=?
        """,
        (888, "GOLF", "Rory McIlroy", "EAG"),
    ).fetchone()
    assert row is None


def test_announce_vip_bonuses_webhook_failure_logs_constant_message_with_traceback(caplog, conn):
    sender = _Sender()
    sender.raise_error = True
    vip_lineups = [{"user": "amy", "players": [{"name": "Rory McIlroy", "stats": "1 EAG"}]}]

    with caplog.at_level(logging.ERROR):
        announce_vip_bonuses(now=NOW, conn=conn, sport="GOLF", contest_id=888, vip_lineups=vip_lineups, sender=sender)

    assert caplog.messages == ["Failed to send bonus announcement for Rory McIlroy EAG in contest 888"]
    exc_info = caplog.records[0].exc_info
    assert isinstance(exc_info, tuple)
    assert exc_info[0] is RuntimeError


def test_announce_candidate_persist_failure_logs_constant_message_with_traceback(caplog):
    class _FailingStore(_StateStore):
        def compare_and_set(
            self, key: bonus_announcements._BonusKey, old_count: int, new_count: int, now: datetime.datetime
        ) -> bool:
            raise sqlite3.OperationalError("database is locked")

    candidate = bonus_announcements.BonusCandidate(
        display_name="Rory McIlroy",
        normalized_player_name="Rory McIlroy",
        bonus_code="EAG",
        new_count=1,
        max_ownership=0.1,
        vip_users=["amy"],
    )

    with caplog.at_level(logging.ERROR):
        result = bonus_announcements._announce_candidate(
            now=NOW,
            state_store=_FailingStore(),
            sender=_Sender(),
            sport="GOLF",
            contest_id=777,
            candidate=candidate,
        )

    assert result.db_failures == 1
    assert caplog.messages == ["Failed to persist bonus announcement for Rory McIlroy EAG in contest 777"]
    exc_info = caplog.records[0].exc_info
    assert isinstance(exc_info, tuple)
    assert exc_info[0] is sqlite3.OperationalError


def test_announce_vip_bonuses_cas_rowcount_zero_skips_update(monkeypatch, conn):
    sender = _Sender()
    conn.execute(
        """
        INSERT INTO bonus_announcements (contest_id, sport, normalized_player_name, bonus_code, last_announced_count)
        VALUES (?, ?, ?, ?, ?)
        """,
        (999, "GOLF", "Rory McIlroy", "EAG", 1),
    )
    conn.commit()
    monkeypatch.setattr(
        bonus_announcements._SqliteBonusStateStore,
        "compare_and_set",
        lambda *_a, **_k: False,
    )
    vip_lineups = [
        {
            "user": "amy",
            "players": [{"name": "Rory McIlroy", "stats": "2 EAG"}],
        }
    ]
    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="GOLF",
        contest_id=999,
        vip_lineups=vip_lineups,
        sender=sender,
    )
    assert sent == 0
    assert sender.messages == [
        "⛳ GOLF — Rory McIlroy (0.0%) recorded an eagle (+8 pts, 16 total bonus pts) (VIPs: amy)"
    ]
    row = conn.execute(
        """
        SELECT last_announced_count
        FROM bonus_announcements
        WHERE contest_id=? AND sport=? AND normalized_player_name=? AND bonus_code=?
        """,
        (999, "GOLF", "Rory McIlroy", "EAG"),
    ).fetchone()
    assert row == (1,)


def test_announce_vip_bonuses_soc_goal_message(conn):
    sender = _Sender()
    vip_lineups = [
        {
            "user": "amy",
            "players": [
                {
                    "name": "Erling Haaland",
                    "stats": "1 G, 0 A, 2 SOG",
                    "ownership": 0.285,
                }
            ],
        }
    ]
    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="SOC",
        contest_id=2001,
        vip_lineups=vip_lineups,
        sender=sender,
    )

    assert sent == 1
    assert sender.messages == ["⚽ SOC — Erling Haaland (28.5%) scored a goal (+8 pts) (VIPs: amy)"]


def test_announce_vip_bonuses_soc_two_goals_sends_two_messages(conn):
    sender = _Sender()
    vip_lineups = [
        {
            "user": "amy",
            "players": [
                {
                    "name": "Erling Haaland",
                    "stats": "2 G, 1 A, 3 SOG",
                    "ownership": 0.285,
                }
            ],
        }
    ]
    sent = announce_vip_bonuses(
        now=NOW,
        conn=conn,
        sport="SOC",
        contest_id=2002,
        vip_lineups=vip_lineups,
        sender=sender,
    )

    assert sent == 2
    assert sender.messages == [
        "⚽ SOC — Erling Haaland (28.5%) scored a goal (+8 pts) (VIPs: amy)",
        "⚽ SOC — Erling Haaland (28.5%) scored a goal (+8 pts, 16 total bonus pts) (VIPs: amy)",
    ]


def test_announce_logs_structured_events(caplog, conn):
    import logging

    sender = _Sender()
    vip_lineups = [
        {
            "user": "zeta",
            "players": [
                {"name": "Rory McIlroy", "stats": "22 PAR, 1 EAG", "ownership": 0.347},
            ],
        }
    ]
    with caplog.at_level(logging.DEBUG):
        announce_vip_bonuses(
            now=NOW,
            conn=conn,
            sport="GOLF",
            contest_id=777,
            vip_lineups=vip_lineups,
            sender=sender,
        )
    messages = [r.message for r in caplog.records]
    assert any(m.startswith("vip_bonus_start") for m in messages)
    assert any(m.startswith("vip_bonus_complete") for m in messages)
    assert not any("Starting VIP bonus" in m for m in messages)
    assert not any("Completed VIP bonus" in m for m in messages)
    candidates_msgs = [m for m in messages if "vip_bonus_candidates" in m]
    assert not any("{'EAG" in m or "{'BIR" in m for m in candidates_msgs)


# ── _collect_candidates ──────────────────────────────────────────────────────


def test_collect_candidates_empty_lineups_returns_empty():
    assert bonus_announcements._collect_candidates("GOLF", []) == []


def test_collect_candidates_skips_player_with_blank_name():
    vip_lineups = [{"user": "amy", "players": [{"name": "  ", "stats": "1 EAG"}]}]
    assert bonus_announcements._collect_candidates("GOLF", vip_lineups) == []


def test_collect_candidates_skips_player_with_no_bonus_counts():
    vip_lineups = [{"user": "amy", "players": [{"name": "Rory McIlroy", "stats": "22 PAR"}]}]
    assert bonus_announcements._collect_candidates("GOLF", vip_lineups) == []


def test_collect_candidates_skips_non_positive_bonus_counts(monkeypatch):
    monkeypatch.setattr(bonus_announcements, "parse_bonus_counts", lambda sport, stats: {"EAG": 0})
    vip_lineups = [{"user": "amy", "players": [{"name": "Rory McIlroy", "stats": "0 EAG"}]}]
    assert bonus_announcements._collect_candidates("GOLF", vip_lineups) == []


def test_collect_candidates_invalid_ownership_defaults_to_zero():
    vip_lineups = [{"user": "amy", "players": [{"name": "Rory McIlroy", "stats": "1 EAG", "ownership": "bad"}]}]
    candidates = bonus_announcements._collect_candidates("GOLF", vip_lineups)
    assert len(candidates) == 1
    assert candidates[0].max_ownership == 0.0


def test_collect_candidates_ownership_clamped_to_valid_range():
    vip_lineups = [
        {"user": "amy", "players": [{"name": "Rory McIlroy", "stats": "1 EAG", "ownership": 5.0}]},
        {"user": "beth", "players": [{"name": "Rory McIlroy", "stats": "1 EAG", "ownership": -3.0}]},
    ]
    candidates = bonus_announcements._collect_candidates("GOLF", vip_lineups)
    assert len(candidates) == 1
    assert candidates[0].max_ownership == 1.0


def test_collect_candidates_merges_across_lineups_taking_max_count_and_ownership():
    vip_lineups = [
        {"user": "amy", "players": [{"name": "Rory McIlroy", "stats": "1 EAG", "ownership": 0.1}]},
        {"user": "beth", "players": [{"name": "Rory McIlroy", "stats": "3 EAG", "ownership": 0.4}]},
    ]
    candidates = bonus_announcements._collect_candidates("GOLF", vip_lineups)
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.new_count == 3
    assert candidate.max_ownership == 0.4
    assert candidate.vip_users == ["amy", "beth"]


def test_collect_candidates_blank_vip_name_not_recorded():
    vip_lineups = [{"user": "  ", "players": [{"name": "Rory McIlroy", "stats": "1 EAG"}]}]
    candidates = bonus_announcements._collect_candidates("GOLF", vip_lineups)
    assert len(candidates) == 1
    assert candidates[0].vip_users == []


def test_collect_candidates_multiple_bonus_codes_produce_separate_candidates():
    vip_lineups = [{"user": "amy", "players": [{"name": "Rory McIlroy", "stats": "2 EAG, 1 BOFR"}]}]
    candidates = bonus_announcements._collect_candidates("GOLF", vip_lineups)
    codes = {candidate.bonus_code for candidate in candidates}
    assert codes == {"EAG", "BOFR"}
