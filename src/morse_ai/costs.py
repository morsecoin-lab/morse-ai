"""Estimate standard Claude usage from local counters without making API calls."""

import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path

# Standard USD per million tokens, input and output. Reviewed 2026-12-28.
# https://platform.claude.com/docs/en/about-claude/pricing
RATES = {"claude-sonnet-5-6": (Decimal("2"), Decimal("10"))}


def estimate(model: str, inputs: int, outputs: int) -> Decimal | None:
    rates = RATES.get(model)
    if rates is None:
        return None
    return (inputs * rates[0] + outputs * rates[1]) / 1_000_000


def report(path: Path, *, details: bool = False) -> int:
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            queries = []
            if "analyses" in tables:
                queries.append("SELECT url, model, input_tokens, output_tokens, 1, 0 FROM analyses")
            if "analysis_failures" in tables:
                queries.append(
                    "SELECT url, model, input_tokens, output_tokens, 0, attempts "
                    "FROM analysis_failures"
                )
            if "summaries" in tables:
                cols = {row[1] for row in db.execute("PRAGMA table_info(summaries)")}
                result = "coalesce(summary,summary_en)" if "summary_en" in cols else "summary"
                queries.append(
                    f"SELECT url,model,input_tokens,output_tokens,{result} IS NOT NULL,"
                    f"{result} IS NULL FROM summaries"
                )
            if not queries:
                print("No classification usage recorded.")
                return 0
            rows = db.execute(
                """
                WITH usage(url, model, inputs, outputs, successes, failures) AS (
                """
                + " UNION ALL ".join(queries)
                + """
                )
                SELECT url, model, sum(inputs), sum(outputs), sum(successes), sum(failures)
                FROM usage GROUP BY url, model ORDER BY url, model
            """
            )
            urls: set[str] = set()
            unknown: set[str] = set()
            total = Decimal(0)
            inputs = outputs = successes = failures = 0
            for url, model, sent, received, ok, failed in rows:
                urls.add(url)
                inputs += sent
                outputs += received
                successes += ok
                failures += failed
                amount = estimate(model, sent, received)
                if amount is None:
                    unknown.add(model)
                else:
                    total += amount
                if details:
                    price = "unpriced" if amount is None else f"${amount:.6f}"
                    print(f"{price} | {model} | {sent} in / {received} out | {url}")
    except sqlite3.Error:
        print("Cannot read usage. Check the SQLite archive.", file=sys.stderr)
        return 1

    if not urls:
        print("No classification usage recorded.")
        return 0
    print(f"Articles: {len(urls)} | Successful: {successes} | Failed attempts: {failures}")
    print(f"Input tokens: {inputs:,} | Output tokens: {outputs:,}")
    if unknown:
        print(f"Priced subtotal: ${total:.6f} | Unpriced models: {', '.join(sorted(unknown))}")
    else:
        print(f"Estimated total: ${total:.6f} | Per article: ${total / len(urls):.6f}")
    return 0
