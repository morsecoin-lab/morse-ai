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


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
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

    def fetch(client: httpx.Client, url: str) -> bytes:
        requests.append(url)
        return b"""<rss version='2.0'><channel><item><title>Radio</title>
        <link>https://example.org/post</link></item></channel></rss>"""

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
