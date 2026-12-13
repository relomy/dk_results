import pytest


class FakeSender:
    """A MessageSender that records every message it is asked to send."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_message(self, message: str) -> None:
        self.messages.append(message)


@pytest.fixture
def sender() -> FakeSender:
    return FakeSender()
