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


ANALYSIS_COLUMNS = """url, model, prompt_version, category, relevance, importance,
    recommended, reason, tags, input_tokens, output_tokens, created_at"""
INSERT_ANALYSIS = f"""INSERT INTO news.analyses ({ANALYSIS_COLUMNS})
VALUES (%s,%s,%s,%s,%s,%s,%s::integer::boolean,%s,%s::jsonb,%s,%s,
        %s::timestamp AT TIME ZONE 'UTC')
ON CONFLICT DO NOTHING"""


def sync(path: Path, *, analyses: bool = False) -> int:
    dsn = getenv("NEWS_DATABASE_URL") or dotenv_values(".env", interpolate=False).get(
        "NEWS_DATABASE_URL"
    )
    if not dsn:
        print("Set NEWS_DATABASE_URL for the news writer.", file=sys.stderr)
        return 1
    jobs = [("articles", COLUMNS, INSERT)]
    if analyses:
        jobs.append(("analyses", ANALYSIS_COLUMNS, INSERT_ANALYSIS))
    summaries: list[str] = []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as archive:
            archive.execute("BEGIN")
            with (
                psycopg.connect(
                    dsn, connect_timeout=10, sslmode="require", prepare_threshold=None
                ) as db,
                db.cursor() as cursor,
            ):
                for table, columns, insert in jobs:
                    total = added = 0
                    rows = archive.execute(f"SELECT {columns} FROM {table}")
                    while batch := rows.fetchmany(250):
                        cursor.executemany(insert, batch)
                        total += len(batch)
                        added += cursor.rowcount
                    summaries.append(
                        f"{table.title()}: {total} | New: {added} | Duplicates: {total - added}"
                    )
    except (sqlite3.Error, psycopg.Error, ValueError) as exc:
        print(
            f"Sync failed ({type(exc).__name__}). Check archive, writer and schema.",
            file=sys.stderr,
        )
        return 1
    print(*summaries, sep="\n")
    return 0
