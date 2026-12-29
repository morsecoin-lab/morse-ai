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
    upload.add_argument(
        "--summaries", action="store_true", help="Include successful summary drafts"
    )
    upload.add_argument(
        "--analyses", action="store_true", help="Include successful classifier results"
    )
    score = commands.add_parser("classify", help="Preview or score local headlines with Claude")
    score.add_argument("--limit", type=int, default=5, help="Maximum articles per run (1-100)")
    score.add_argument(
        "--retry-failed",
        action="store_true",
        help="Select only articles with two or more failed validations",
    )
    score.add_argument("--execute", action="store_true", help="Allow paid Claude requests")
    costs = commands.add_parser("costs", help="Estimate local Claude usage in USD")
    costs.add_argument("--details", action="store_true", help="Show each URL and model")
    editor = commands.add_parser(
        "summarize", help="Preview or draft Korean and English RSS summaries"
    )
    editor.add_argument(
        "--authorized-bodies",
        type=Path,
        metavar="FILE",
        help="Use only approved local JSONL bodies, without fetching feeds",
    )
    editor.add_argument("--source", choices=FEEDS)
    editor.add_argument("--language", choices=("ko", "en", "both"), default="both")
    action = editor.add_mutually_exclusive_group()
    action.add_argument(
        "--saved", action="store_true", help="Read local drafts without network calls"
    )
    action.add_argument(
        "--execute", action="store_true", help="Send article content to Claude (paid)"
    )
    editor.add_argument("--limit", type=int, default=1)
    for command in (rss, upload, score, costs, editor):
        command.add_argument("--db", type=Path, default=Path("data/articles.sqlite3"))
    for command in (score, editor):
        command.add_argument("--cloud", action="store_true", help="Check shared request limits")
    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "summarize":
        from .editor import summarize

        if not 1 <= args.limit <= 20:
            editor.error("--limit must be between 1 and 20")
        if args.saved and args.authorized_bodies:
            editor.error("--saved cannot be combined with --authorized-bodies")
        return summarize(
            args.db,
            args.limit,
            args.execute,
            args.source,
            args.language,
            args.saved,
            args.authorized_bodies,
            cloud=args.cloud,
        )
    if args.command == "costs":
        from .costs import report

        return report(args.db, details=args.details)
    if args.command == "classify":
        from .classifier import classify

        if not 1 <= args.limit <= 100:
            score.error("--limit must be between 1 and 100")
        return classify(args.db, args.limit, args.execute, args.retry_failed, cloud=args.cloud)
    if args.command == "sync":
        return sync(args.db, analyses=args.analyses, summaries=args.summaries)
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
