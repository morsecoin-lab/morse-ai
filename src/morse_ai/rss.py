"""Read public feeds into a local metadata archive."""

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from time import sleep
from typing import Any
from urllib.parse import unquote_plus, urlsplit, urlunsplit

import feedparser  # type: ignore[import-untyped]
import httpx

FEEDS = {
    "arrl": "https://www.arrl.org/news/rss",
    "amsat": "https://www.amsat.org/feed/",
    "rsgb": "https://rsgb.org/main/feed/",
    "hackaday": "https://hackaday.com/tag/ham-radio/feed/",
    "nasa": "https://www.nasa.gov/feed/",
}
MAX_BYTES = 2_000_000


@dataclass
class Result:
    fetched: int = 0
    added: int = 0
    duplicates: int = 0
    skipped: int = 0


def normalize(link: str) -> str | None:
    try:
        parts = urlsplit(link.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        return None
    host = parts.hostname
    if any(c.isspace() for c in host) or "\\" in host:
        return None
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != (443 if parts.scheme == "https" else 80):
        host += f":{port}"
    query = "&".join(
        item
        for item in parts.query.split("&")
        if not unquote_plus(item.partition("=")[0]).lower().startswith("utm_")
    )
    return urlunsplit((parts.scheme, host, parts.path or "/", query, ""))


def download(client: httpx.Client, url: str) -> tuple[bytes, str]:
    for attempt in range(2):
        try:
            with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
                if response.status_code in (502, 503, 504) and not attempt:
                    pass
                else:
                    response.raise_for_status()
                    # HTTPX decodes compressed data before iter_bytes applies chunk_size.
                    encoding = response.headers.get("content-encoding", "identity")
                    if encoding.strip().lower() != "identity":
                        raise ValueError("Unexpected compressed feed")
                    data = bytearray()
                    for chunk in response.iter_bytes(chunk_size=65536):
                        if len(data) + len(chunk) > MAX_BYTES:
                            raise ValueError("Feed exceeds size limit")
                        data.extend(chunk)
                    return bytes(data), str(response.url)
        except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
            if attempt:
                raise
        sleep(1)
    raise RuntimeError("Retry exhausted")


def parse_feed(content: bytes, feed_url: str) -> list[dict[str, Any]]:
    feed = feedparser.parse(
        BytesIO(content),
        response_headers={"content-location": feed_url, "content-type": "application/xml"},
    )
    if feed.bozo or not feed.version:
        raise ValueError("Invalid RSS or Atom document")
    return list(feed.entries)


def ingest(db: sqlite3.Connection, source: str, content: bytes, feed_url: str = "") -> Result:
    entries = parse_feed(content, feed_url)
    result = Result(fetched=len(entries))
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS articles (
            url TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL,
            published_at TEXT, collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        for entry in entries:
            title = entry.get("title", "").strip()
            url = normalize(entry.get("link", ""))
            if not title or not url:
                result.skipped += 1
                continue
            published = None
            date = entry.get("published_parsed")
            if date:
                try:
                    published = datetime.fromtimestamp(calendar.timegm(date), UTC).isoformat()
                except (OverflowError, OSError, ValueError):
                    pass
            inserted = db.execute(
                """INSERT INTO articles (url,source,title,published_at) VALUES (?,?,?,?)
                   ON CONFLICT(url) DO NOTHING""",
                (url, source, title, published),
            )
            if inserted.rowcount:
                result.added += 1
            else:
                result.duplicates += 1
    return result


def collect(client: httpx.Client, db: sqlite3.Connection, sources: list[str]) -> int:
    failures = 0
    for source in sources:
        try:
            content, feed_url = download(client, FEEDS[source])
            result = ingest(db, source, content, feed_url)
        except (httpx.HTTPError, ValueError, sqlite3.Error) as error:
            print(f"{source}: failed ({error})")
            failures += 1
            continue
        print(
            f"{source}: fetched={result.fetched} new={result.added} "
            f"duplicates={result.duplicates} skipped={result.skipped}"
        )
    print(f"Sources: {len(sources)} | Failed: {failures}")
    return int(failures > 0)
