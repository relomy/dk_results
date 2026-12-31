import pytest
import requests

from dk_results.bot.discord_rest import DiscordRest, DiscordSendError

URL = "https://discord.com/api/v10/channels/123/messages"
HEADERS = {"Authorization": "Bot tok"}
HELLO = {"content": "hello", "allowed_mentions": {"parse": []}}


def _client(post, sleeps):
    return DiscordRest("tok", 123, post=post, sleep=sleeps.append)


def test_send_message_posts(make_post, sleeps):
    post = make_post()

    _client(post, sleeps).send_message("hello")

    assert post.requests == [{"url": URL, "json": HELLO, "headers": HEADERS, "timeout": 15}]
    assert sleeps == []


def test_send_message_propagates_timeout(make_post, sleeps):
    post = make_post(requests.Timeout("slow"))

    with pytest.raises(requests.Timeout):
        _client(post, sleeps).send_message("hello")


def test_send_message_raises_on_http_error(make_post, make_response, sleeps):
    post = make_post(
        make_response(403, {"message": "Missing Access", "code": 50001}, text='{"message": "Missing Access"}')
    )

    with pytest.raises(DiscordSendError) as excinfo:
        _client(post, sleeps).send_message("hello")

    assert str(excinfo.value) == 'Discord message post failed (status=403): {"message": "Missing Access"}'
    assert excinfo.value.status_code == 403
    assert len(post.requests) == 1
    assert sleeps == []


def test_send_message_retries_429_after_retry_after(make_post, make_response, sleeps):
    limited = make_response(429, {"message": "You are being rate limited.", "retry_after": 1.25, "global": False})
    post = make_post(limited, make_response(200))

    _client(post, sleeps).send_message("hello")

    sent = {"url": URL, "json": HELLO, "headers": HEADERS, "timeout": 15}
    assert post.requests == [sent, sent]
    assert sleeps == [1.25]


def test_send_message_gives_up_after_three_rate_limited_attempts(make_post, make_response, sleeps):
    limited = make_response(429, {"retry_after": 0.5}, text='{"retry_after": 0.5}')
    post = make_post(limited)

    with pytest.raises(DiscordSendError) as excinfo:
        _client(post, sleeps).send_message("hello")

    assert str(excinfo.value) == 'Discord message post failed (status=429): {"retry_after": 0.5}'
    assert len(post.requests) == 3
    assert sleeps == [0.5, 0.5]


def test_send_message_waits_one_second_when_429_has_no_retry_after(make_post, make_response, sleeps):
    post = make_post(make_response(429, text="<html>rate limited</html>"), make_response(200))

    _client(post, sleeps).send_message("hello")

    assert len(post.requests) == 2
    assert sleeps == [1.0]


def _contents(post):
    return [request["json"]["content"] for request in post.requests]


def test_send_message_splits_long_message_at_paragraphs(make_post, sleeps):
    post = make_post()
    a, b, c = "a" * 800, "b" * 800, "c" * 800

    _client(post, sleeps).send_message(f"{a}\n\n{b}\n\n{c}")

    assert _contents(post) == [f"{a}\n\n{b}", c]
    assert [request["json"]["allowed_mentions"] for request in post.requests] == [{"parse": []}] * 2
    assert {request["url"] for request in post.requests} == {URL}


def test_send_message_sends_1900_characters_as_one_piece(make_post, sleeps):
    post = make_post()
    message = "x" * 1000 + "\n\n" + "y" * 898

    _client(post, sleeps).send_message(message)

    assert _contents(post) == [message]


def test_send_message_splits_long_paragraph_at_lines(make_post, sleeps):
    post = make_post()
    lines = ["a" * 700, "b" * 700, "c" * 700]

    _client(post, sleeps).send_message("\n".join(lines))

    assert _contents(post) == ["a" * 700 + "\n" + "b" * 700, "c" * 700]


def test_send_message_cuts_long_line_every_1900_characters(make_post, sleeps):
    post = make_post()

    _client(post, sleeps).send_message("z" * 4000 + "\nend")

    assert _contents(post) == ["z" * 1900, "z" * 1900, "z" * 200 + "\nend"]


def test_send_message_stops_at_failed_piece(make_post, make_response, sleeps):
    post = make_post(make_response(200), make_response(500, text="server error"), make_response(200))

    with pytest.raises(DiscordSendError) as excinfo:
        _client(post, sleeps).send_message("a" * 1800 + "\n\n" + "b" * 1800 + "\n\n" + "c" * 1800)

    assert str(excinfo.value) == "Discord message post failed (status=500): server error"
    assert _contents(post) == ["a" * 1800, "b" * 1800]


def test_post_message_returns_the_new_message_id(make_post, make_response, sleeps):
    post = make_post(make_response(200, {"id": "987"}))

    assert _client(post, sleeps).post_message("hello") == "987"
    assert post.requests == [{"url": URL, "json": HELLO, "headers": HEADERS, "timeout": 15}]


def test_post_message_returns_no_id_for_a_split_message(make_post, make_response, sleeps):
    post = make_post(make_response(200, {"id": "987"}))

    assert _client(post, sleeps).post_message("a" * 1800 + "\n\n" + "b" * 1800) is None
    assert len(post.requests) == 2


@pytest.mark.parametrize("body", [{}, {"id": "../1"}, {"id": 5}, []], ids=["missing", "not-digits", "int", "list"])
def test_post_message_returns_no_id_when_the_answer_names_none(make_post, make_response, sleeps, body):
    assert _client(make_post(make_response(200, body)), sleeps).post_message("hello") is None


def test_post_message_returns_no_id_when_the_answer_is_not_json(make_post, make_response, sleeps):
    post = make_post(make_response(200, text="<html>"))

    assert _client(post, sleeps).post_message("hello") is None


def test_edit_message_patches_the_message_without_pinging(make_post, make_response, sleeps):
    patch = make_post(make_response(429, {"retry_after": 2}), make_response(200))

    DiscordRest("tok", 123, patch=patch, sleep=sleeps.append).edit_message("987", "hello")

    sent = {"url": f"{URL}/987", "json": HELLO, "headers": HEADERS, "timeout": 15}
    assert patch.requests == [sent, sent]
    assert sleeps == [2.0]


def test_edit_message_raises_on_http_error(make_post, make_response, sleeps):
    patch = make_post(make_response(404, text="Unknown Message"))

    with pytest.raises(DiscordSendError) as excinfo:
        DiscordRest("tok", 123, patch=patch, sleep=sleeps.append).edit_message("987", "hello")

    assert str(excinfo.value) == "Discord message edit failed (status=404): Unknown Message"


def test_edit_message_refuses_text_over_one_message(make_post, sleeps):
    patch = make_post()

    with pytest.raises(ValueError, match="1901 characters"):
        DiscordRest("tok", 123, patch=patch, sleep=sleeps.append).edit_message("987", "x" * 1901)

    assert patch.requests == []


def test_post_file_uploads_it_with_a_message_that_pings_nobody(make_response, sleeps):
    requests_made = []
    answers = [make_response(429, {"retry_after": 0.5}), make_response(200)]

    def upload(url, **kwargs):
        requests_made.append({"url": url, **kwargs})
        return answers.pop(0)

    client = DiscordRest("tok", 123, upload=upload, sleep=sleeps.append)

    client.post_file("hello", "a.gif", b"GIF", "image/gif")

    sent = {
        "url": URL,
        "data": {"payload_json": '{"content": "hello", "allowed_mentions": {"parse": []}}'},
        "files": {"files[0]": ("a.gif", b"GIF", "image/gif")},
        "headers": HEADERS,
        "timeout": 60,
    }
    assert requests_made == [sent, sent]
    assert sleeps == [0.5]


def test_post_file_refuses_text_too_long_for_one_message(sleeps):
    client = DiscordRest("tok", 123, sleep=sleeps.append)

    with pytest.raises(ValueError, match="1901 characters"):
        client.post_file("x" * 1901, "a.gif", b"GIF", "image/gif")


def test_post_file_does_not_follow_a_redirect(monkeypatch, make_response, sleeps):
    followed = []

    def post(url, *, allow_redirects=True, **kwargs):
        followed.append(allow_redirects)
        return make_response(302, text="moved")

    monkeypatch.setattr(requests, "post", post)

    with pytest.raises(DiscordSendError) as excinfo:
        _client(None, sleeps).post_file("hello", "a.gif", b"GIF", "image/gif")

    assert followed == [False]
    assert excinfo.value.status_code == 302


@pytest.mark.parametrize("status", [204, 404], ids=["deleted", "already-gone"])
def test_delete_message_deletes_it(make_post, make_response, sleeps, status):
    delete = make_post(make_response(429, {"retry_after": 2}), make_response(status))

    DiscordRest("tok", 123, delete=delete, sleep=sleeps.append).delete_message("987")

    sent = {"url": f"{URL}/987", "headers": HEADERS, "timeout": 15}
    assert delete.requests == [sent, sent]
    assert sleeps == [2.0]


def test_delete_message_raises_on_http_error(make_post, make_response, sleeps):
    delete = make_post(make_response(403, text="Missing Access"))

    with pytest.raises(DiscordSendError) as excinfo:
        DiscordRest("tok", 123, delete=delete, sleep=sleeps.append).delete_message("987")

    assert str(excinfo.value) == "Discord message delete failed (status=403): Missing Access"
