"""Post a GIF of each final replay whose contest had a results message and a VIP in the cash, one at a time.

A replay where no VIP finished on or above the cash line is skipped before anything is drawn, and stays skipped.

A contest is sent at most once. "posting" is saved before the send, and only an answer that shows Discord did not
take the message lets it be tried again. A send cut off by a crash, a timeout or a server error may or may not
have arrived, so it is never repeated: a missing GIF is better than the same one twice.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import requests
from urllib3.exceptions import NewConnectionError

from dk_results.bot.discord_rest import DiscordSendError
from dk_results.contest_replay import UNUSABLE, final_margins, live_replay_key
from dk_results.feed.object_store import ObjectStore
from dk_results.persistence.notification_store import NotificationStore
from dk_results.replay_gif import state as gif_state
from dk_results.replay_gif.render import Renderer, RenderError

logger = logging.getLogger(__name__)

# How long after its results message a contest's GIF may still be posted. Replays have turned final up to about
# 3 hours after it.
POST_WINDOW = datetime.timedelta(hours=6)
# How far back results messages are read, so an expired contest is logged once and then remembered.
LOOKBACK = datetime.timedelta(days=7)
MAX_ATTEMPTS = 3
_READ_FAILED = "the replay could not be read"

Message = Callable[[Mapping[str, Any]], str]
"""The message's text for one replay document."""


@dataclass
class GifReport:
    """The contests ``posted`` (in a dry run, the ones that would be), ``skipped``, ``failed`` and ``waiting`` for a
    final replay.
    """

    posted: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)


class FileSender(Protocol):
    """``DiscordRest.post_file``: post one message with a file attached.

    What it raises decides whether the send is tried again:

    - `DiscordSendError` from 400 to 499: refused, so tried again; 413 (file too large) is given up at once.
    - `requests.ConnectTimeout`, or a `requests.ConnectionError` from a connection that never opened: not sent,
      tried again.
    - `ValueError`: not sent and never will be, so given up.
    - Anything else (a redirect, a server error, a read timeout, a lost connection): may have arrived, so never
      sent again.
    """

    def post_file(self, message: str, filename: str, content: bytes, content_type: str) -> None: ...


class _NotFinal(Exception):
    pass


def _final_replay(store: ObjectStore, contest_id: str) -> dict[str, Any]:
    replay = store.get_json(live_replay_key(contest_id))
    if replay is None or replay.get("ends_final") is not True:
        raise _NotFinal
    return replay


def _cash_skip(replay: Mapping[str, Any]) -> str | None:
    """Why the replay's last step gives no GIF to post, or ``None`` when a VIP finished in the cash.

    Level with the cash line is in the cash, whatever it paid.
    """
    margins = final_margins(replay)
    if any(margin is not None and margin >= 0 for margin in margins):
        return None
    if margins and all(margin is None for margin in margins):
        return "no VIP's place against the cash line is known at the end"
    return "no VIP finished in the cash"


def _never_connected(error: requests.ConnectionError) -> bool:
    """Whether no connection opened (DNS failure, connection refused), so nothing was sent."""
    cause = error.args[0] if error.args else None
    return isinstance(getattr(cause, "reason", None), NewConnectionError)


def _was_refused(error: Exception) -> bool:
    """Whether ``error`` shows the message did not reach the channel."""
    if isinstance(error, DiscordSendError):
        return 400 <= error.status_code < 500
    if isinstance(error, requests.ConnectTimeout):
        return True
    return isinstance(error, requests.ConnectionError) and _never_connected(error)


@dataclass
class _Run:
    store: ObjectStore
    renderer: Renderer
    sender: FileSender | None
    message: Message
    directory: Path
    now: datetime.datetime
    state: gif_state.State
    report: GifReport = field(default_factory=GifReport)

    @property
    def dry_run(self) -> bool:
        return self.sender is None

    def save(self) -> None:
        if not self.dry_run:
            gif_state.save(self.directory, self.state)

    def give_up(self, contest_id: str, contest: gif_state.Contest, reason: str) -> None:
        contest.status, contest.reason = "gave_up", reason
        self.save()
        self.report.failed.append(contest_id)
        verb = "would give up" if self.dry_run else "gave up"
        logger.warning("replay_gif %s contest_id=%s reason=%s", verb, contest_id, reason)

    def retry_later(self, contest_id: str, contest: gif_state.Contest, reason: str) -> None:
        if contest.attempts >= MAX_ATTEMPTS:
            self.give_up(contest_id, contest, f"{contest.attempts} tries, the last: {reason}")
            return
        contest.status, contest.reason = "waiting", reason
        self.save()
        self.report.failed.append(contest_id)
        logger.info("replay_gif contest_id=%s try %d failed: %s", contest_id, contest.attempts, reason)

    def handle_due(self, contest_id: str, results_at: datetime.datetime) -> None:
        contest = self.state.contests.setdefault(contest_id, gif_state.Contest())
        if contest.status == "posting":
            self.give_up(contest_id, contest, "a send was cut off; it may or may not have been posted")
        if contest.status != "waiting":
            return
        if self.now - results_at > POST_WINDOW:
            self.give_up(contest_id, contest, f"too late to post; {contest.reason}")
        elif contest.attempts >= MAX_ATTEMPTS:
            self.give_up(contest_id, contest, f"{contest.attempts} tries, the last: {contest.reason}")
        else:
            self.attempt(contest_id, contest)

    def skip(self, contest_id: str, contest: gif_state.Contest, reason: str) -> None:
        contest.status, contest.reason = "skipped", reason
        self.save()
        self.report.skipped.append(contest_id)
        logger.info("replay_gif skipped contest_id=%s; %s", contest_id, reason)

    def unusable(self, contest_id: str, contest: gif_state.Contest, error: Exception) -> None:
        """A damaged replay file, which uses up a try."""
        contest.attempts += 1
        self.retry_later(contest_id, contest, f"the replay is not valid: {error}")

    def read_failed(self, contest_id: str, contest: gif_state.Contest, error: Exception) -> None:
        """Note a replay that could not be fetched."""
        # The traceback once; the same outage can last for hours.
        if contest.reason != _READ_FAILED:
            logger.warning("replay_gif contest_id=%s could not read the replay", contest_id, exc_info=error)
        contest.reason = _READ_FAILED
        self.save()
        self.report.failed.append(contest_id)

    def read(self, contest_id: str, contest: gif_state.Contest) -> dict[str, Any] | None:
        """The final replay to draw, or ``None`` with what stopped it noted. A damaged file uses up a try; an R2
        failure does not. A replay with no VIP in the cash is skipped.
        """
        try:
            replay = _final_replay(self.store, contest_id)
            return replay if self.cashed(contest_id, contest, replay) else None
        except _NotFinal:
            if contest.reason == _READ_FAILED:
                contest.reason = gif_state.Contest.reason
                self.save()
            self.report.waiting.append(contest_id)
        except UNUSABLE as error:
            self.unusable(contest_id, contest, error)
        except Exception as error:  # noqa: BLE001 (read_failed logs it)
            self.read_failed(contest_id, contest, error)
        return None

    def cashed(self, contest_id: str, contest: gif_state.Contest, replay: Mapping[str, Any]) -> bool:
        """Whether a VIP finished in the cash, skipping the contest if not. A damaged file raises."""
        reason = _cash_skip(replay)
        if reason:
            self.skip(contest_id, contest, reason)
        return not reason

    def attempt(self, contest_id: str, contest: gif_state.Contest) -> None:
        replay = self.read(contest_id, contest)
        if replay is None:
            return
        # Counted first, so a try that takes the whole job down is not repeated for ever.
        contest.attempts += 1
        contest.reason = "the run ended during a try"
        self.save()
        try:
            with tempfile.TemporaryDirectory() as work:
                gif = self.renderer.render(replay, Path(work))
            text = self.message(replay)
        except Exception as error:
            if not isinstance(error, RenderError):
                logger.warning("replay_gif contest_id=%s could not make the GIF", contest_id, exc_info=True)
            self.retry_later(contest_id, contest, str(error))
            return
        if gif is None:
            self.skip(contest_id, contest, "nothing to draw")
            return
        self.send(contest_id, contest, text, gif)

    def send_failed(self, contest_id: str, contest: gif_state.Contest, error: Exception) -> None:
        """See `FileSender` for what each error means."""
        if isinstance(error, ValueError):
            self.give_up(contest_id, contest, f"the message was not sent: {error}")
        elif isinstance(error, DiscordSendError) and error.status_code == 413:
            self.give_up(contest_id, contest, str(error))
        elif _was_refused(error):
            self.retry_later(contest_id, contest, str(error))
        else:
            self.give_up(contest_id, contest, f"the send may or may not have been posted: {error}")

    def send(self, contest_id: str, contest: gif_state.Contest, text: str, gif: bytes) -> None:
        if self.sender is None:
            self.report.posted.append(contest_id)
            logger.info("replay_gif dry run would post contest_id=%s bytes=%d message=%r", contest_id, len(gif), text)
            return
        contest.status = "posting"
        self.save()
        try:
            self.sender.post_file(text, f"replay-{contest_id}.gif", gif, "image/gif")
        except (DiscordSendError, requests.RequestException, OSError, ValueError) as error:
            self.send_failed(contest_id, contest, error)
            return
        contest.status, contest.reason = "posted", ""
        self.save()
        self.report.posted.append(contest_id)
        logger.info("replay_gif posted contest_id=%s bytes=%d", contest_id, len(gif))


def publish_replay_gifs(
    *,
    store: ObjectStore,
    notifications: NotificationStore,
    renderer: Renderer,
    sender: FileSender | None,
    message: Message,
    directory: Path,
    now: datetime.datetime,
) -> GifReport:
    """Send each due GIF, oldest results message first. Without a ``sender`` it is a dry run that saves nothing.

    The caller holds the job's lock on ``directory``.
    """
    saved = gif_state.load(directory)
    if saved is None:
        # A dry run before posting was ever on reports what it would send had it been on.
        since = now if sender is not None else now - POST_WINDOW
        saved = gif_state.State(since.isoformat())
    run = _Run(store, renderer, sender, message, directory, now, saved)
    earliest = max(datetime.datetime.fromisoformat(saved.since), now - LOOKBACK)
    due = notifications.first_results_since(earliest)
    saved.contests = {key: value for key, value in saved.contests.items() if key in {str(i) for i, _ in due}}
    run.save()
    for dk_id, results_at in due:
        run.handle_due(str(dk_id), results_at)
    return run.report


def preview_gif(store: ObjectStore, renderer: Renderer, message: Message, contest_id: str) -> tuple[str, bytes] | str:
    """The message and GIF of one contest, whenever it ran, or why it would get none.

    Raises `LookupError` without a final replay.
    """
    try:
        replay = _final_replay(store, contest_id)
    except _NotFinal:
        raise LookupError(f"contest {contest_id} has no final replay") from None
    if skip := _cash_skip(replay):
        return skip
    with tempfile.TemporaryDirectory() as work:
        gif = renderer.render(replay, Path(work))
    return "nothing to draw" if gif is None else (message(replay), gif)
