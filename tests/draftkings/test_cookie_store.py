import logging
import pickle

import pytest

from dk_results.draftkings.cookies import CookiesNotRefreshedError, write_cookies_pickle_atomic
from tests.conftest import DK_COOKIE

STALE_WARNING = (
    "DraftKings cookies are stale (3.0h old, last refreshed 2026-12-12 17:36 EST); using them anyway; "
    "is refresh_cookies.py running?"
)


def test_stale_pickle_is_loaded_with_one_warning_and_no_export(make_cookie_store, caplog):
    store = make_cookie_store(age_hours=3)

    with caplog.at_level(logging.WARNING):
        loaded = store.load()

    assert loaded == [DK_COOKIE]
    assert caplog.messages == [STALE_WARNING]
    assert store.export.calls == 0


def test_fresh_pickle_loads_without_warning(make_cookie_store, caplog):
    store = make_cookie_store(age_hours=1)

    with caplog.at_level(logging.WARNING):
        assert store.load() == [DK_COOKIE]

    assert caplog.messages == []


def test_missing_pickle_names_refresh_script(make_cookie_store):
    store = make_cookie_store(age_hours=None)

    with pytest.raises(CookiesNotRefreshedError) as excinfo:
        store.load()

    assert (
        str(excinfo.value) == f"No cookie pickle at {store.path}; run refresh_cookies.py to export the browser cookies"
    )
    assert store.export.calls == 0


def test_malformed_pickle_names_refresh_script(make_cookie_store):
    store = make_cookie_store(age_hours=1)
    store.path.write_bytes(pickle.dumps(["not-a-cookie"]))

    with pytest.raises(CookiesNotRefreshedError) as excinfo:
        store.load()

    assert str(excinfo.value) == (
        f"Cookie pickle at {store.path} is malformed; run refresh_cookies.py to export the browser cookies"
    )


def test_export_and_save_rewrites_the_pickle(make_cookie_store):
    store = make_cookie_store(age_hours=3)

    assert store.export_and_save() == [DK_COOKIE]

    assert store.export.calls == 1
    assert pickle.loads(store.path.read_bytes()) == [DK_COOKIE]
    assert [p.name for p in store.path.parent.iterdir()] == ["dk_auth_cookies.pkl"]


def test_atomic_write_replaces_the_old_pickle(tmp_path):
    target = tmp_path / "c.pkl"
    target.write_bytes(pickle.dumps(["old"]))

    write_cookies_pickle_atomic([DK_COOKIE], str(target))

    assert pickle.loads(target.read_bytes()) == [DK_COOKIE]
    assert [p.name for p in tmp_path.iterdir()] == ["c.pkl"]


def test_failed_write_keeps_the_old_pickle_and_leaves_no_temp_file(tmp_path):
    target = tmp_path / "c.pkl"
    target.write_bytes(pickle.dumps(["old"]))

    def failing_dump(_obj, _file):
        raise OSError("disk full")

    with pytest.raises(OSError, match=r"^disk full$"):
        write_cookies_pickle_atomic([DK_COOKIE], str(target), dump=failing_dump)

    assert pickle.loads(target.read_bytes()) == ["old"]
    assert [p.name for p in tmp_path.iterdir()] == ["c.pkl"]
