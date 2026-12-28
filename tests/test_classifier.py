import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from morse_ai.__main__ import main
from morse_ai.classifier import Assessment, classify


@pytest.fixture
def archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / "news.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE articles(url TEXT PRIMARY KEY,source,title,published_at)")
        db.executemany(
            "INSERT INTO articles VALUES (?, 'arrl', 'CW event', null)", [("a",), ("b",)]
        )
    return path


def test_preview_and_missing_key(archive: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["morse_ai", "classify", "--db", str(archive)])
    with patch("anthropic.Anthropic") as client:
        assert main() == 0
        assert classify(archive, 1, True) == 1
        client.assert_not_called()
    monkeypatch.setattr(sys, "argv", ["morse_ai", "classify", "--limit", "0"])
    with pytest.raises(SystemExit):
        main()


def test_resume(archive: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    with patch("anthropic.Anthropic") as client:
        parse = client.return_value.__enter__.return_value.messages.parse
        msg = parse.return_value
        msg.stop_reason = "end_turn"
        msg.parsed_output = Assessment(
            category="morse", relevance=90, importance=60, reason="CW", tags=["CW"]
        )
        msg.usage.input_tokens = 55
        msg.usage.output_tokens = 20
        assert classify(archive, 1, True) == 0
        msg.stop_reason = "max_tokens"
        assert classify(archive, 2, True) == 1
        msg.stop_reason = "end_turn"
        assert classify(archive, 2, True) == 0
        assert classify(archive, 2, True) == 0
        assert parse.call_count == 3
    with closing(sqlite3.connect(archive)) as db:
        assert db.execute("SELECT sum(recommended),sum(input_tokens) FROM analyses").fetchone() == (
            2,
            110,
        )


@pytest.mark.parametrize("bad", [101, -1, "75", True])
def test_score_validation(bad: object) -> None:
    with pytest.raises(ValidationError):
        Assessment.model_validate(
            dict(category="morse", relevance=bad, importance=45, reason="CW", tags=["CW"])
        )
