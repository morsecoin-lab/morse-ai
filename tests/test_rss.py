import sqlite3
from contextlib import closing

import httpx
import pytest

from morse_ai import rss

RSS = b"""<rss version="2.0"><channel>
<item><title>CW</title><link>https://Example.org:443/news?id=1&amp;utm_source=r#x</link>
<pubDate>Wed, 01 Jan 2025 09:00:00 +0900</pubDate></item>
<item><title>Copy</title><link>https://example.org/news?id=1</link></item>
<item><title>Missing</title></item>
<item><title>Unsafe</title><link>javascript:alert(1)</link></item>
</channel></rss>"""


def test_metadata_and_repeated_import() -> None:
    with closing(sqlite3.connect(":memory:")) as db:
        assert rss.ingest(db, "arrl", RSS) == rss.Result(4, 1, 1, 2)
        assert rss.ingest(db, "amsat", RSS) == rss.Result(4, 0, 2, 2)
        assert db.execute("SELECT url,title,source,published_at FROM articles").fetchall() == [
            ("https://example.org/news?id=1", "CW", "arrl", "2025-01-01T00:00:00+00:00")
        ]


def test_atom_without_publication_date() -> None:
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom">
    <entry><title>QSO</title><link href="https://example.org/a"/></entry></feed>"""
    with closing(sqlite3.connect(":memory:")) as db:
        assert rss.ingest(db, "rsgb", atom).added == 1
        assert db.execute("SELECT published_at FROM articles").fetchone() == (None,)


def test_failure_isolated_and_transient_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rss, "sleep", lambda _: None)
    responses = iter(
        [
            httpx.Response(200, content=b"<bad"),
            httpx.Response(503),
            httpx.Response(200, content=RSS),
        ]
    )
    with (
        closing(sqlite3.connect(":memory:")) as db,
        httpx.Client(transport=httpx.MockTransport(lambda _: next(responses))) as client,
    ):
        assert rss.collect(client, db, ["arrl", "amsat"]) == 1
        assert db.execute("SELECT source FROM articles").fetchall() == [("amsat",)]


def test_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rss, "MAX_BYTES", 10)
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=RSS))
    ) as client:
        with pytest.raises(ValueError, match="size limit"):
            rss.download(client, rss.FEEDS["arrl"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://EXAMPLE.org:443/post?utm_campaign=a&id=2#top", "https://example.org/post?id=2"),
        ("http://example.org:8080/?id=3", "http://example.org:8080/?id=3"),
        ("https://user@example.org/path", None),
        ("https://example.org:bad/path", None),
        ("/relative", None),
    ],
)
def test_normalize(raw: str, expected: str | None) -> None:
    assert rss.normalize(raw) == expected
