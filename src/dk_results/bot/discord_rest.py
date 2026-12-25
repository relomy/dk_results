import time
from collections.abc import Callable
from typing import Any, Protocol

import requests

MAX_ATTEMPTS = 3
"""Posts per message chunk, counting retries after a 429."""
DEFAULT_RETRY_AFTER = 1.0
CHUNK_LIMIT = 1900
"""Characters per posted piece: `WebhookSender`'s limit, under Discord's 2000."""


class DiscordSendError(Exception):
    """Discord answered a message post with a non-2xx status; the message was not delivered."""

    def __init__(self, status_code: int, body: str) -> None:
        super().__init__(f"Discord message post failed (status={status_code}): {body}")
        self.status_code = status_code


class HttpResponse(Protocol):
    """The parts of an HTTP response `DiscordRest` reads."""

    status_code: int

    @property
    def text(self) -> str: ...

    def json(self) -> Any: ...


class HttpPost(Protocol):
    """``requests.post`` as `DiscordRest` calls it."""

    def __call__(self, url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float) -> HttpResponse: ...


def _requests_post(url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float) -> HttpResponse:
    return requests.post(url, json=json, headers=headers, timeout=timeout)


def _pack(pieces: list[str], separator: str, limit: int) -> list[str]:
    """Greedily join consecutive ``pieces`` with ``separator`` into blocks of at most ``limit``.

    A piece longer than ``limit`` becomes a block of its own.
    """
    blocks: list[str] = []
    for piece in pieces:
        if blocks and len(blocks[-1]) + len(separator) + len(piece) <= limit:
            blocks[-1] += separator + piece
        else:
            blocks.append(piece)
    return blocks


def _split_lines(paragraph: str, limit: int) -> list[str]:
    """Split an over-long paragraph at line breaks, cutting any over-long line every ``limit`` characters."""
    pieces: list[str] = []
    for line in paragraph.splitlines():
        pieces.extend(line[start : start + limit] for start in range(0, max(len(line), 1), limit))
    return _pack(pieces, "\n", limit)


def _split_message(text: str, limit: int = CHUNK_LIMIT) -> list[str]:
    """Split ``text`` into ordered pieces of at most ``limit`` characters.

    Text within the limit is one piece, unchanged. Longer text splits where `WebhookSender` splits
    (blank lines, then line breaks, then mid-line), packing each piece as full as the limit allows.
    """
    chunks: list[str] = []
    for block in _pack(text.split("\n\n"), "\n\n", limit):
        chunks.extend([block] if len(block) <= limit else _split_lines(block, limit))
    return chunks


def _retry_after(response: HttpResponse) -> float:
    """Seconds Discord asked us to wait before retrying a 429, or 1s when the body doesn't say."""
    try:
        return float(response.json()["retry_after"])
    except (ValueError, TypeError, KeyError):
        return DEFAULT_RETRY_AFTER


class DiscordRest:
    """Minimal REST client for posting messages to a Discord channel."""

    def __init__(
        self,
        token: str,
        channel_id: int,
        *,
        post: HttpPost = _requests_post,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.token = token
        self.channel_id = channel_id
        self._post = post
        self._sleep = sleep

    def send_message(self, message: str) -> None:
        """Post a message to the configured channel, split into ordered pieces when over `CHUNK_LIMIT`.

        Raises `DiscordSendError` on a non-2xx response, including a 429 that persists for
        `MAX_ATTEMPTS` posts; pieces after the failed one are not sent.
        """
        for piece in _split_message(message):
            self._post_piece(piece)

    def _post_piece(self, content: str) -> None:
        url = f"https://discord.com/api/v10/channels/{self.channel_id}/messages"
        headers = {"Authorization": f"Bot {self.token}"}
        # Contest and VIP names are other people's text, so nothing in a message may ping.
        payload = {"content": content, "allowed_mentions": {"parse": []}}
        response = self._post(url, json=payload, headers=headers, timeout=15)
        for _ in range(MAX_ATTEMPTS - 1):
            if response.status_code != 429:
                break
            self._sleep(_retry_after(response))
            response = self._post(url, json=payload, headers=headers, timeout=15)
        if not 200 <= response.status_code < 300:
            raise DiscordSendError(response.status_code, response.text[:500])
