import json as jsonlib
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
    """Discord answered a message post, edit or delete with a non-2xx status; it did not take effect."""

    def __init__(self, status_code: int, body: str, action: str = "post") -> None:
        super().__init__(f"Discord message {action} failed (status={status_code}): {body}")
        self.status_code = status_code


class HttpResponse(Protocol):
    """The parts of an HTTP response `DiscordRest` reads."""

    status_code: int

    @property
    def text(self) -> str: ...

    def json(self) -> Any: ...


class HttpRequest(Protocol):
    """``requests.post`` / ``requests.patch`` as `DiscordRest` calls them."""

    def __call__(self, url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float) -> HttpResponse: ...


def _requests_post(url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float) -> HttpResponse:
    return requests.post(url, json=json, headers=headers, timeout=timeout)


class HttpDelete(Protocol):
    """``requests.delete`` as `DiscordRest` calls it."""

    def __call__(self, url: str, *, headers: dict[str, str], timeout: float) -> HttpResponse: ...


def _requests_delete(url: str, *, headers: dict[str, str], timeout: float) -> HttpResponse:
    return requests.delete(url, headers=headers, timeout=timeout)


class HttpUpload(Protocol):
    """``requests.post`` with a multipart body, as `DiscordRest` calls it."""

    def __call__(
        self,
        url: str,
        *,
        data: dict[str, str],
        files: dict[str, tuple[str, bytes, str]],
        headers: dict[str, str],
        timeout: float,
    ) -> HttpResponse: ...


def _requests_upload(
    url: str,
    *,
    data: dict[str, str],
    files: dict[str, tuple[str, bytes, str]],
    headers: dict[str, str],
    timeout: float,
) -> HttpResponse:
    # A redirect comes after Discord has taken the request, so following it could hide that the file was posted.
    return requests.post(url, data=data, files=files, headers=headers, timeout=timeout, allow_redirects=False)


def _requests_patch(url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float) -> HttpResponse:
    return requests.patch(url, json=json, headers=headers, timeout=timeout)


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


def _message_id(response: HttpResponse) -> str | None:
    """The posted message's id, or ``None`` when the answer names none: the message was delivered all the same."""
    try:
        message_id = response.json()["id"]
    except (ValueError, TypeError, KeyError):
        return None
    # It becomes part of an address, so only Discord's digits are kept.
    return message_id if isinstance(message_id, str) and message_id.isdigit() else None


class DiscordRest:
    """Minimal REST client for posting, editing and deleting messages in a Discord channel."""

    def __init__(
        self,
        token: str,
        channel_id: int,
        *,
        post: HttpRequest = _requests_post,
        patch: HttpRequest = _requests_patch,
        upload: HttpUpload = _requests_upload,
        delete: HttpDelete = _requests_delete,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.token = token
        self.channel_id = channel_id
        self._post = post
        self._patch = patch
        self._upload = upload
        self._delete = delete
        self._sleep = sleep

    def send_message(self, message: str) -> None:
        """Post a message to the configured channel, split into ordered pieces when over `CHUNK_LIMIT`.

        Raises `DiscordSendError` on a non-2xx response, including a 429 that persists for
        `MAX_ATTEMPTS` posts; pieces after the failed one are not sent.
        """
        self.post_message(message)

    def post_message(self, message: str) -> str | None:
        """`send_message`, returning the new message's id; ``None`` when split into several messages."""
        url = self._messages_url()
        responses = [self._request(self._post, url, piece, "post") for piece in _split_message(message)]
        return _message_id(responses[0]) if len(responses) == 1 else None

    def post_file(self, message: str, filename: str, content: bytes, content_type: str) -> None:
        """Post one message with a file attached.

        Raises `ValueError` for text too long for one message, `DiscordSendError` as a send does.
        """
        if len(message) > CHUNK_LIMIT:
            raise ValueError(f"cannot attach a file to {len(message)} characters (limit {CHUNK_LIMIT})")
        url, headers = self._messages_url(), self._headers()
        data = {"payload_json": jsonlib.dumps(self._payload(message))}
        files = {"files[0]": (filename, content, content_type)}
        self._answered(lambda: self._upload(url, data=data, files=files, headers=headers, timeout=60), "post")

    def edit_message(self, message_id: str, message: str) -> None:
        """Replace one message's text; editing notifies no one.

        Raises `ValueError` for text too long for one message, `DiscordSendError` as a send does.
        """
        if len(message) > CHUNK_LIMIT:
            raise ValueError(f"cannot edit a message to {len(message)} characters (limit {CHUNK_LIMIT})")
        self._request(self._patch, f"{self._messages_url()}/{message_id}", message, "edit")

    def delete_message(self, message_id: str) -> None:
        """Delete one message; one already gone counts as deleted.

        Raises `DiscordSendError` on any other non-2xx response, as a send does.
        """
        url, headers = f"{self._messages_url()}/{message_id}", self._headers()
        try:
            self._answered(lambda: self._delete(url, headers=headers, timeout=15), "delete")
        except DiscordSendError as error:
            if error.status_code != 404:
                raise

    def _messages_url(self) -> str:
        return f"https://discord.com/api/v10/channels/{self.channel_id}/messages"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bot {self.token}"}

    def _payload(self, content: str) -> dict[str, Any]:
        # Contest and VIP names are other people's text, so nothing in a message may ping.
        return {"content": content, "allowed_mentions": {"parse": []}}

    def _request(self, request: HttpRequest, url: str, content: str, action: str) -> HttpResponse:
        headers, payload = self._headers(), self._payload(content)
        return self._answered(lambda: request(url, json=payload, headers=headers, timeout=15), action)

    def _answered(self, request: Callable[[], HttpResponse], action: str) -> HttpResponse:
        """``request``'s answer, repeated after a 429; raises `DiscordSendError` unless it is a 2xx."""
        response = request()
        for _ in range(MAX_ATTEMPTS - 1):
            if response.status_code != 429:
                break
            self._sleep(_retry_after(response))
            response = request()
        if not 200 <= response.status_code < 300:
            raise DiscordSendError(response.status_code, response.text[:500], action)
        return response
