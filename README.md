# Morse AI

Morse AI is the news curation project for [Morse Coin](https://github.com/morsecoin-lab/morse-coin). It focuses on amateur radio, Morse code, and telecommunications.

## Development

Install Python 3.12 and uv. No API credentials are required.

```sh
uv sync --locked
uv run python -m morse_ai --help
uv run python -m morse_ai --version
```

## Collect news

Run from the repository root. The default sources are ARRL, AMSAT, RSGB, Hackaday's ham radio feed, and NASA's general feed.

```sh
# Collect all five feeds
uv run python -m morse_ai collect

# Select sources and use a separate archive
uv run python -m morse_ai collect --source arrl --source amsat --db data/radio.sqlite3
```

Use `--source` with `arrl`, `amsat`, `rsgb`, `hackaday`, or `nasa`. Repeat the flag to combine sources.

The collector saves metadata in the `articles` table of `data/articles.sqlite3` by default. Each row contains the normalized URL, source, title, publication time in UTC when available, and collection time. Article bodies are discarded. The default archive is ignored by Git.

| Counter | Meaning |
| --- | --- |
| `fetched` | Entries parsed from the feed |
| `new` | Rows added to the archive |
| `duplicates` | Entries whose normalized URL already exists |
| `skipped` | Entries missing a title or usable HTTP(S) link |

Run the same command again to check for new stories. The first entry for each URL is retained across sources and runs. URL matching ignores fragments, UTM parameters, host casing, and default ports. Other query parameters are preserved.

A failed source leaves successful imports intact. The command prints the failure count and exits with status 1 if any source failed. Rerun it to retry.

## Checks

Tests use local fixtures, mocked HTTP responses, and in-memory SQLite databases. No live feeds are required.

```sh
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest
```

## Roadmap

1. Sync collected metadata to Supabase.
2. Rank articles and draft multilingual summaries with source references.
3. Send drafts to Morse Coin for human review before publication.

Keep credentials in a local `.env` file. Use synthetic fixtures in tests.
