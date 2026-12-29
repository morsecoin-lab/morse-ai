import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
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
        create = client.return_value.__enter__.return_value.messages.create
        msg = create.return_value
        msg.stop_reason = "end_turn"
        valid = Assessment(category="morse", relevance=90, importance=60, reason="CW", tags=["CW"])
        msg.content = [SimpleNamespace(type="text", text=valid.model_dump_json())]
        msg.usage.input_tokens = 55
        msg.usage.output_tokens = 20
        assert classify(archive, 1, True) == 0
        msg.stop_reason = "max_tokens"
        assert classify(archive, 2, True) == 1
        msg.stop_reason = "end_turn"
        assert classify(archive, 2, True) == 0
        assert classify(archive, 2, True) == 0
        assert create.call_count == 3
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


@pytest.mark.parametrize("blank", ["", "  \t "])
def test_tag_validation(blank: str) -> None:
    item = Assessment(category="morse", relevance=90, importance=60, reason="CW", tags=[" CW "])
    assert item.tags == ["CW"]
    with pytest.raises(ValidationError):
        Assessment.model_validate({**item.model_dump(), "tags": ["CW", blank]})


def test_repeated_failures_and_usage(archive: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    with patch("anthropic.Anthropic") as client:
        create = client.return_value.__enter__.return_value.messages.create
        msg = create.return_value
        msg.usage.input_tokens = 55
        msg.usage.output_tokens = 20
        msg.stop_reason = "max_tokens"
        msg.content = []
        assert classify(archive, 2, True) == 1
        msg.stop_reason = "end_turn"
        msg.content = [SimpleNamespace(type="text", text="{}")]
        assert classify(archive, 2, True) == 1
        valid = Assessment(
            category="morse", relevance=90, importance=60, reason="CW", tags=[" CW "]
        )
        msg.content = [SimpleNamespace(type="text", text=valid.model_dump_json())]
        assert classify(archive, 2, True) == 0
        assert create.call_count == 3
        with closing(sqlite3.connect(archive)) as db:
            assert db.execute(
                "SELECT url, attempts, input_tokens, output_tokens FROM analysis_failures"
            ).fetchall() == [("a", 2, 110, 40)]
            assert db.execute("SELECT url,tags FROM analyses").fetchall() == [("b", '["CW"]')]
        assert classify(archive, 2, True, retry_failed=True) == 0
        assert classify(archive, 2, True, retry_failed=True) == 0
        assert create.call_count == 4


def test_cloud_checks_before_limit_and_reserves_before_call(
    archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    with patch("anthropic.Anthropic") as client, patch("morse_ai.cloud.check") as check:
        check.side_effect = [{"b": "headline"}, {}]
        assert classify(archive, 1, True, cloud=True) == 0
        check.assert_called_with({"b": "headline"}, reserve=True)
        client.return_value.__enter__.return_value.messages.create.assert_not_called()
