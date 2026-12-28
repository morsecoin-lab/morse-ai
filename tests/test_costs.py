import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from morse_ai.__main__ import main
from morse_ai.costs import estimate, report


def test_pricing() -> None:
    assert estimate("claude-sonnet-5-6", 41811, 10150) == Decimal("0.185122")
    assert estimate("unknown", 1, 1) is None


def test_missing_or_empty_archive(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "missing.db"
    assert report(path) == 1
    assert not path.exists()
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE articles(url)")
        assert report(path) == 0
        db.execute("CREATE TABLE analyses(url, model, input_tokens, output_tokens)")
        assert report(path) == 0
    assert capsys.readouterr().out.count("No classification usage") == 2


def test_costs_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "news.db"
    monkeypatch.setattr(sys, "argv", ["morse_ai", "costs", "--db", str(path), "--details"])
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE analyses(url,model,input_tokens,output_tokens)")
        db.execute("INSERT INTO analyses VALUES ('a','claude-sonnet-5-6',100,20)")
        db.commit()
        assert main() == 0
        assert "Estimated total: $0.000400" in capsys.readouterr().out
        db.execute("CREATE TABLE analysis_failures(url,model,input_tokens,output_tokens,attempts)")
        db.execute("INSERT INTO analysis_failures VALUES ('a','claude-sonnet-5-6',200,40,2)")
        db.commit()
        assert main() == 0
        out = capsys.readouterr().out
        assert "Articles: 1 | Successful: 1 | Failed attempts: 2" in out
        assert "Per article: $0.001200" in out
        assert "300 in / 60 out | a" in out
        db.execute("INSERT INTO analyses VALUES ('b','unknown',1,2)")
        db.commit()
        assert report(path) == 0
        out = capsys.readouterr().out
        assert "Priced subtotal: $0.001200 | Unpriced models: unknown" in out
        assert "Per article" not in out
