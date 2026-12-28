"""Import a local archive without modifying existing rows."""

import sqlite3
import sys
from contextlib import closing
from os import getenv
from pathlib import Path

import psycopg
from dotenv import dotenv_values

COLUMNS = "url, source, title, published_at, collected_at"
INSERT = f"""INSERT INTO news.articles ({COLUMNS})
VALUES (%s, %s, %s, %s, %s::timestamp AT TIME ZONE 'UTC')
ON CONFLICT DO NOTHING"""


def sync(path: Path) -> int:
    dsn = getenv("NEWS_DATABASE_URL") or dotenv_values(".env", interpolate=False).get(
        "NEWS_DATABASE_URL"
    )
    if not dsn:
        print("Set NEWS_DATABASE_URL for the news writer.", file=sys.stderr)
        return 1
    total = added = 0
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as archive:
            rows = archive.execute(f"SELECT {COLUMNS} FROM articles")
            with (
                psycopg.connect(
                    dsn, connect_timeout=10, sslmode="require", prepare_threshold=None
                ) as db,
                db.cursor() as cursor,
            ):
                while batch := rows.fetchmany(250):
                    cursor.executemany(INSERT, batch)
                    total += len(batch)
                    added += cursor.rowcount
    except (sqlite3.Error, psycopg.Error, ValueError) as exc:
        print(
            f"Sync failed ({type(exc).__name__}). Check archive, writer and schema.",
            file=sys.stderr,
        )
        return 1
    print(f"Articles: {total} | New: {added} | Duplicates: {total - added}")
    return 0
