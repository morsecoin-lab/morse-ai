"""Command-line entry point for Morse AI."""

import sqlite3
from argparse import ArgumentParser
from contextlib import closing
from importlib.metadata import version
from pathlib import Path

import httpx

from .rss import FEEDS, collect
from .sync import sync


def main() -> int:
    parser = ArgumentParser(description="Morse AI news curation tools")
    parser.add_argument("--version", action="version", version=version("morse-ai"))
    commands = parser.add_subparsers(dest="command")
    rss = commands.add_parser("collect", help="Collect RSS metadata into SQLite")
    rss.add_argument("--source", choices=FEEDS, action="append", help="Repeat to select feeds")
    upload = commands.add_parser("sync", help="Copy existing SQLite metadata to Supabase")
    for command in (rss, upload):
        command.add_argument("--db", type=Path, default=Path("data/articles.sqlite3"))
    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "sync":
        return sync(args.db)
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with (
        closing(sqlite3.connect(args.db)) as db,
        httpx.Client(
            timeout=10,
            headers={"User-Agent": "MorseAI/0.1 (+https://github.com/morsecoin-lab/morse-ai)"},
        ) as client,
    ):
        return collect(client, db, list(dict.fromkeys(args.source or FEEDS)))


if __name__ == "__main__":
    raise SystemExit(main())
