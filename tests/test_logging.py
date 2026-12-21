import logging

import pytest

import dk_results.logging as app_logging


@pytest.fixture(autouse=True)
def _restore_logging_state():
    root = logging.getLogger()
    original_root_level = root.level
    original_handlers = list(root.handlers)
    original_library_levels = {name: logging.getLogger(name).level for name in app_logging.NOISY_LIBRARY_LOGGERS}
    yield
    for handler in list(root.handlers):
        if handler not in original_handlers:
            root.removeHandler(handler)
            handler.close()
    root.handlers.clear()
    for handler in original_handlers:
        root.addHandler(handler)
    root.setLevel(original_root_level)
    for name, level in original_library_levels.items():
        logging.getLogger(name).setLevel(level)


def test_configure_logging_applies_levels_and_idempotent_handler(monkeypatch):
    root = logging.getLogger()
    root.handlers.clear()
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    logging.getLogger("googleapiclient.discovery").setLevel(logging.DEBUG)
    logging.getLogger("urllib3").setLevel(logging.DEBUG)
    logging.getLogger("charset_normalizer").setLevel(logging.DEBUG)
    logging.getLogger("google_auth_httplib2").setLevel(logging.DEBUG)
    logging.getLogger("dfs_common.sheets").setLevel(logging.DEBUG)

    logger = app_logging.configure_logging()
    assert logger is root
    assert root.level == logging.WARNING
    assert len(root.handlers) == 1
    assert logging.getLogger("googleapiclient.discovery").level == logging.INFO
    assert logging.getLogger("urllib3").level == logging.INFO
    assert logging.getLogger("charset_normalizer").level == logging.INFO
    assert logging.getLogger("google_auth_httplib2").level == logging.INFO
    assert logging.getLogger("dfs_common.sheets").level == logging.WARNING


def test_configure_logging_defaults_to_info_on_pi(monkeypatch):
    root = logging.getLogger()
    root.handlers.clear()
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    monkeypatch.setenv("DK_PLATFORM", "pi")

    logger = app_logging.configure_logging()

    assert logger is root
    assert root.level == logging.INFO

    logger = app_logging.configure_logging()

    assert logger is root
    assert len(root.handlers) == 1
    assert logging.getLogger("googleapiclient.discovery").level == logging.INFO
    assert logging.getLogger("urllib3").level == logging.INFO
    assert logging.getLogger("charset_normalizer").level == logging.INFO
    assert logging.getLogger("google_auth_httplib2").level == logging.INFO
    assert logging.getLogger("dfs_common.sheets").level == logging.WARNING


def test_pi_log_level_overrides_still_give_debug(monkeypatch):
    root = logging.getLogger()
    monkeypatch.setenv("DK_PLATFORM", "pi")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    assert app_logging.configure_logging().level == logging.DEBUG

    monkeypatch.delenv("LOG_LEVEL")
    assert app_logging.configure_logging(level_override="DEBUG").level == logging.DEBUG
    assert root.level == logging.DEBUG


def test_unrecognised_log_level_falls_back_to_info(monkeypatch):
    root = logging.getLogger()
    monkeypatch.setenv("LOG_LEVEL", "DEBGU")
    assert app_logging.configure_logging().level == logging.INFO

    monkeypatch.delenv("LOG_LEVEL")
    assert app_logging.configure_logging(level_override="nonsense").level == logging.INFO
    assert root.level == logging.INFO
