import logging
import pickle

from dk_results.cli.refresh_cookies import refresh
from tests.conftest import DK_COOKIE


def test_refresh_writes_the_exported_cookies_and_exits_zero(make_cookie_store, caplog):
    store = make_cookie_store(age_hours=3)

    with caplog.at_level(logging.INFO):
        assert refresh(store) == 0

    assert pickle.loads(store.path.read_bytes()) == [DK_COOKIE]
    assert caplog.messages == [f"Refreshed 1 DraftKings cookies into {store.path}"]


def test_refresh_fails_loudly_and_keeps_the_old_pickle_when_export_fails(make_cookie_store, caplog):
    def failing_export():
        raise RuntimeError("yt-dlp failed to export browser cookies (exit code 1)")

    store = make_cookie_store(age_hours=3, export=failing_export)
    old = store.path.read_bytes()

    with caplog.at_level(logging.INFO):
        assert refresh(store) == 1

    assert store.path.read_bytes() == old
    assert caplog.messages == [f"Failed to refresh DraftKings cookies into {store.path}"]
    assert caplog.records[0].exc_info is not None
    assert str(caplog.records[0].exc_info[1]) == "yt-dlp failed to export browser cookies (exit code 1)"
