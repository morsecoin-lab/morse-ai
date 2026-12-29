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


INSERT_SUMMARY = """INSERT INTO news.summaries
(url, model, prompt_version, summary_ko, summary_en, body_source, body_chars,
 input_tokens, output_tokens, created_at)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::timestamp AT TIME ZONE 'UTC')
ON CONFLICT DO NOTHING"""


def summary_query(archive: sqlite3.Connection) -> str:
    columns = {row[1] for row in archive.execute("PRAGMA table_info(summaries)")}
    if not columns:
        return "SELECT NULL WHERE 0"
    english = "summary_en" if "summary_en" in columns else "NULL"
    source = "body_source" if "body_source" in columns else "'rss'"
    return f"""SELECT url, model, prompt_version, summary, {english}, {source},
        body_chars, input_tokens, output_tokens, created_at FROM summaries
        WHERE summary IS NOT NULL OR {english} IS NOT NULL"""


def sync(path: Path, *, analyses: bool = False, summaries: bool = False) -> int:
    dsn = getenv("NEWS_DATABASE_URL") or dotenv_values(".env", interpolate=False).get(
        "NEWS_DATABASE_URL"
    )
    if not dsn:
        print("Set NEWS_DATABASE_URL for the news writer.", file=sys.stderr)
        return 1
    jobs = [("articles", f"SELECT {COLUMNS} FROM articles", INSERT)]
    if analyses:
        jobs.append(("analyses", f"SELECT {ANALYSIS_COLUMNS} FROM analyses", INSERT_ANALYSIS))
    reports: list[str] = []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as archive:
            archive.execute("BEGIN")
            if summaries:
                jobs.append(("summaries", summary_query(archive), INSERT_SUMMARY))
            with (
                psycopg.connect(
                    dsn, connect_timeout=10, sslmode="require", prepare_threshold=None
                ) as db,
                db.cursor() as cursor,
            ):
                for table, query, insert in jobs:
                    total = added = 0
                    rows = archive.execute(query)
                    while batch := rows.fetchmany(250):
                        cursor.executemany(insert, batch)
                        total += len(batch)
                        added += cursor.rowcount
                    reports.append(
                        f"{table.title()}: {total} | New: {added} | Duplicates: {total - added}"
                    )
    except (sqlite3.Error, psycopg.Error, ValueError) as exc:
        print(
            f"Sync failed ({type(exc).__name__}). Check archive, writer and schema.",
            file=sys.stderr,
        )
        return 1
    print(*reports, sep="\n")
    return 0
