"""Scheduled RSS pipeline. Only trusted deployment configuration enables paid calls."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager, redirect_stdout
from pathlib import Path
from tempfile import gettempdir
from typing import Protocol

import boto3  # type: ignore[import-untyped]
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


PARAMETERS = {
    "/morse-ai/production/NEWS_DATABASE_URL": "NEWS_DATABASE_URL",
    "/morse-ai/production/ANTHROPIC_API_KEY": "ANTHROPIC_API_KEY",
}


@contextmanager
def credentials() -> Iterator[None]:
    if not os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        if not all(os.getenv(k) for k in PARAMETERS.values()):
            raise RuntimeError("Missing pipeline credentials")
        yield
        return

    # Re-read on warm invocations so rotations do not require a redeploy.
    try:
        response = boto3.client("ssm", region_name="ap-northeast-2").get_parameters(
            Names=list(PARAMETERS), WithDecryption=True
        )
        values = {
            PARAMETERS[item["Name"]]: item["Value"]
            for item in response["Parameters"]
            if item["Type"] == "SecureString" and item["Value"].strip()
        }
    except Exception:
        raise RuntimeError("Parameter Store lookup failed") from None
    if response.get("InvalidParameters") or len(values) != len(PARAMETERS):
        raise RuntimeError("Missing secure pipeline credentials")
    previous = {key: os.getenv(key) for key in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for key, old in previous.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def handler(event: object, context: Context) -> dict[str, str]:
    if os.getenv("MORSE_PIPELINE_ENABLED") != "true":
        return {"status": "disabled"}
    with credentials():
        return execute(context)


def execute(context: Context) -> dict[str, str]:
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


def connection_check(event: object, context: Context) -> dict[str, str]:
    """Validate the deployed read path without starting collection or paid AI calls."""
    try:
        with (
            credentials(),
            psycopg.connect(
                os.environ["NEWS_DATABASE_URL"],
                connect_timeout=10,
                sslmode="require",
                prepare_threshold=None,
            ) as db,
        ):
            db.read_only = True
            row = db.execute(
                "SELECT current_user, count(*) FROM news.recommended_urls(ARRAY[]::text[])"
            ).fetchone()
            if row != ("morse_news_ingest", 0):
                raise RuntimeError("Unexpected database role")
    except Exception as exc:
        raise RuntimeError(f"Connection check failed ({type(exc).__name__})") from None
    return {"status": "connected"}
