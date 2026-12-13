from dk_results.feed import default_writer


def test_build_bonus_sender_respects_notifications_enabled(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK", "https://example.test/webhook")
    monkeypatch.setenv("DISCORD_NOTIFICATIONS_ENABLED", "false")

    assert default_writer.build_bonus_sender() is None
