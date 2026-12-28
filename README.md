# Morse AI

Morse AI is the news curation project for [Morse Coin](https://github.com/morsecoin-lab/morse-coin). It focuses on amateur radio, Morse code, and telecommunications.

## Development

The current build includes a Python 3.12 package and CLI smoke tests. No API credentials are required.

```sh
uv sync --locked
uv run python -m morse_ai --help
uv run python -m morse_ai --version
```

## Checks

```sh
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest
```

## Roadmap

1. Collect RSS entries, preserve source links, and remove duplicates.
2. Rank articles and draft multilingual summaries with source references.
3. Send drafts to Morse Coin for human review before publication.

Keep credentials in a local `.env` file. Use synthetic fixtures in tests.
