"""Scheduled RSS pipeline. Only trusted deployment configuration enables paid calls."""

import os
import sqlite3
from contextlib import closing, redirect_stdout
from pathlib import Path
from tempfile import gettempdir
from typing import Protocol

import httpx
import psycopg

from .classifier import SCHEMA, classify
from .editor import prepare, summarize
from .rss import FEEDS, collect
from .sync import sync


class Context(Protocol):
    def get_remaining_time_in_millis(self) -> int: ...


def recommendations(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as archive:
        urls = [row[0] for row in archive.execute("SELECT url FROM articles")]
    with psycopg.connect(
        os.environ["NEWS_DATABASE_URL"],
        connect_timeout=10,
        sslmode="require",
        prepare_threshold=None,
    ) as db:
        return {
            row[0]
            for row in db.execute("SELECT url FROM news.recommended_urls(%s::text[])", (urls,))
        }


def run(path: Path, context: Context) -> str:
    def guard() -> None:
        if context.get_remaining_time_in_millis() < 120_000:
            raise TimeoutError("Insufficient time for another request")

    def checkpoint() -> None:
        if sync(path, analyses=True, summaries=True):
            raise RuntimeError("Sync failed")

    guard()
    with closing(sqlite3.connect(path)) as db:
        db.execute(SCHEMA)
        prepare(db)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='articles'").fetchone():
            checkpoint()
        with httpx.Client(
            timeout=10,
            headers={"User-Agent": "MorseAI/0.1 (+https://github.com/morsecoin-lab/morse-ai)"},
        ) as client:
            partial = collect(client, db, list(FEEDS))
    checkpoint()
    guard()
    try:
        failed = classify(path, 30, True, cloud=True, before_call=guard)
    finally:
        checkpoint()
    if failed:
        raise RuntimeError("Classification failed")
    guard()
    urls = recommendations(path)
    if urls:
        try:
            failed = summarize(path, 5, True, cloud=True, recommended_urls=urls, before_call=guard)
        finally:
            checkpoint()
        if failed:
            raise RuntimeError("Summary failed")
    if partial:
        raise RuntimeError("Feed unavailable")
    return "completed"


def handler(event: object, context: Context) -> dict[str, str]:
    if os.getenv("MORSE_PIPELINE_ENABLED") != "true":
        return {"status": "disabled"}
    if not all(os.getenv(k) for k in ("NEWS_DATABASE_URL", "ANTHROPIC_API_KEY")):
        raise RuntimeError("Missing pipeline credentials")
    # Reuse committed results on warm retries. Never log publisher text or drafts.
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink):
            status = run(Path(gettempdir()) / "morse-news.sqlite3", context)
    except Exception as exc:
        kinds = [type(exc).__name__]
        if exc.__context__ is not None:
            kinds.insert(0, type(exc.__context__).__name__)
        raise RuntimeError(f"Pipeline failed ({' -> '.join(kinds)})") from None
    return {"status": status}
