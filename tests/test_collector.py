import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from morse_ai import rss
from morse_ai.__main__ import main


@pytest.mark.parametrize(("status", "attempts"), [(404, 1), (429, 1), (502, 2), (503, 2), (504, 2)])
def test_http_retry_limit(status: int, attempts: int, monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status)

    monkeypatch.setattr(rss, "sleep", lambda _: None)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(httpx.HTTPStatusError) as caught:
            rss.download(client, rss.FEEDS["arrl"])
    assert caught.value.response.status_code == status
    assert len(requests) == attempts


@pytest.mark.parametrize(
    "error", [httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError]
)
def test_network_retry_limit(
    error: type[httpx.RequestError], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def fail(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise error("offline", request=request)

    monkeypatch.setattr(rss, "sleep", lambda _: None)
    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        with pytest.raises(error):
            rss.download(client, rss.FEEDS["arrl"])
    assert calls == 2


def test_collect_cli_reopens_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "nested" / "articles.sqlite3"
    requests: list[str] = []

    def fetch(client: httpx.Client, url: str) -> tuple[bytes, str]:
        requests.append(url)
        return (
            b"""<rss version='2.0'><channel><item><title>Radio</title>
        <link>https://example.org/post</link></item></channel></rss>""",
            url,
        )

    monkeypatch.setattr(rss, "download", fetch)
    monkeypatch.setattr(
        sys,
        "argv",
        ["morse_ai", "collect", "--db", str(path), "--source", "arrl", "--source", "arrl"],
    )
    assert main() == 0
    assert "new=1 duplicates=0" in capsys.readouterr().out
    assert main() == 0
    assert "new=0 duplicates=1" in capsys.readouterr().out
    assert requests == [rss.FEEDS["arrl"]] * 2
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT source,title FROM articles").fetchall() == [("arrl", "Radio")]


def test_invalid_source_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["morse_ai", "collect", "--source", "unknown"])
    with pytest.raises(SystemExit) as caught:
        main()
    assert caught.value.code == 2


def test_no_subcommand_shows_help(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["morse_ai"])
    assert main() == 0
    assert "collect" in capsys.readouterr().out


def test_compressed_feed_rejected_before_reading() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"invalid gzip")
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ValueError, match="Unexpected compressed feed"):
            rss.download(client, rss.FEEDS["arrl"])


def test_relative_link_after_retry_and_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rss, "sleep", lambda _: None)
    target = "https://example.org/news/feed.xml"
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("disconnected", request=request)
        if str(request.url) != target:
            return httpx.Response(302, headers={"Location": target})
        return httpx.Response(
            200,
            content=b"""<rss version="2.0"><channel>
            <item><title>CW</title><link>post</link></item></channel></rss>""",
        )

    with (
        closing(sqlite3.connect(":memory:")) as db,
        httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True) as client,
    ):
        assert rss.collect(client, db, ["arrl"]) == 0
        assert calls == [rss.FEEDS["arrl"], rss.FEEDS["arrl"], target]
        assert db.execute("SELECT url FROM articles").fetchall() == [
            ("https://example.org/news/post",)
        ]
