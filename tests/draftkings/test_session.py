import logging
import pickle

from requests.cookies import RequestsCookieJar

from dk_results.draftkings import session as session_module


def test_feed_session_loads_a_stale_pickle_without_exporting(make_cookie_store):
    store = make_cookie_store(age_hours=3)

    session = session_module.AuthSession(store).get_session()

    assert store.export.calls == 0
    assert session.cookies.get("a", domain=".draftkings.com") == "b"


def test_auth_session_defers_cookie_load_until_get_session(make_cookie_store):
    store = make_cookie_store(age_hours=None)

    session = session_module.AuthSession(store)

    assert session.session is None


def test_auth_session_get_session_caches_result(make_cookie_store):
    session = session_module.AuthSession(make_cookie_store(age_hours=1))
    result = session.get_session()

    assert session.session is result
    assert session.get_session() is result


def test_cj_from_pickle_missing(tmp_path, caplog):
    session = session_module.AuthSession.__new__(session_module.AuthSession)
    missing = str(tmp_path / "missing.pkl")
    with caplog.at_level(logging.ERROR):
        assert session.cj_from_pickle(missing) is None
    (record,) = caplog.records
    assert record.levelno == logging.ERROR
    assert record.getMessage().startswith(f"File {missing} not found [")
    assert record.exc_info is None


def test_setup_session_clears_existing_cookie(monkeypatch):
    jar = RequestsCookieJar()
    jar.set("dup", "1", domain="example.com", path="/", expires=1)

    class FakeSession:
        def __init__(self):
            self.cookies = RequestsCookieJar()
            self.cookies.set("dup", "old", domain="example.com", path="/")

    monkeypatch.setattr(session_module.requests, "Session", lambda: FakeSession())

    session = session_module.AuthSession.__new__(session_module.AuthSession)
    result = session.setup_session(jar)

    assert jar.get("dup") is None
    assert result.cookies.get("dup") == "old"


def test_cj_from_pickle_loads(tmp_path):
    jar = RequestsCookieJar()
    jar.set("a", "1", domain="example.com", path="/")
    path = tmp_path / "cookies.pkl"
    with open(path, "wb") as f:
        pickle.dump(jar, f)

    session = session_module.AuthSession.__new__(session_module.AuthSession)
    loaded = session.cj_from_pickle(str(path))

    assert loaded is not None
    assert loaded.get("a") == "1"


def test_setup_session_skips_cookie_without_expires(monkeypatch):
    jar = RequestsCookieJar()
    jar.set("noexp", "1", domain="example.com", path="/")

    class FakeSession:
        def __init__(self):
            self.cookies = RequestsCookieJar()

    monkeypatch.setattr(session_module.requests, "Session", lambda: FakeSession())

    session = session_module.AuthSession.__new__(session_module.AuthSession)
    result = session.setup_session(jar)

    assert result.cookies.get("noexp") == "1"


def test_setup_session_is_silent_when_nothing_is_duplicated(monkeypatch, caplog):
    jar = RequestsCookieJar()
    jar.set("a", "1", domain="example.com", path="/", expires=1)

    class FakeSession:
        def __init__(self):
            self.cookies = RequestsCookieJar()

    monkeypatch.setattr(session_module.requests, "Session", lambda: FakeSession())

    session = session_module.AuthSession.__new__(session_module.AuthSession)
    with caplog.at_level(logging.DEBUG):
        session.setup_session(jar)

    assert caplog.records == []
