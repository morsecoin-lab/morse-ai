import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest

from morse_ai.__main__ import main
from morse_ai.sync import sync


def test_no_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NEWS_DATABASE_URL", raising=False)
    assert sync(tmp_path / "missing") == 1


def test_sync_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    path = tmp_path / "missing"
    assert sync(path) == 1
    assert not path.exists()


def test_sync_batches_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    path = tmp_path / "archive.db"
    monkeypatch.setattr(sys, "argv", ["morse_ai", "sync", "--db", str(path)])
    with closing(sqlite3.connect(path)) as archive, archive:
        archive.execute("CREATE TABLE articles(url,source,title,published_at,collected_at)")
        archive.executemany(
            "INSERT INTO articles VALUES (?, 'test','title',null,'2026-01-01')",
            [(f"https://example.org/{i}",) for i in range(251)],
        )
    with patch("morse_ai.sync.psycopg.connect") as connect:
        transaction = connect.return_value
        cursor = transaction.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.rowcount = 1
        assert main() == 0
        assert "New: 2 | Duplicates: 249" in capsys.readouterr().out
        assert [len(call.args[1]) for call in cursor.executemany.call_args_list] == [250, 1]
        assert sync(path, summaries=True) == 0
        assert "Summaries: 0" in capsys.readouterr().out
        cursor.executemany.side_effect = [None, psycopg.OperationalError("sensitive")]
        assert main() == 1
        assert transaction.__exit__.call_args.args[0] is psycopg.OperationalError
        assert "sensitive" not in capsys.readouterr().err


def test_analysis_sync_order_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from morse_ai.classifier import SCHEMA

    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    path = tmp_path / "archive.db"
    monkeypatch.setattr(sys, "argv", ["morse_ai", "sync", "--analyses", "--db", str(path)])
    with closing(sqlite3.connect(path)) as archive, archive:
        archive.execute("CREATE TABLE articles(url,source,title,published_at,collected_at)")
        archive.execute("INSERT INTO articles VALUES ('url','arrl','test',null,'2026-01-01')")
        archive.execute(SCHEMA)
        archive.execute("""INSERT INTO analyses VALUES
            ('url','model','v1','morse',90,60,1,'CW','["CW"]',55,20,'2026-01-01')""")
    with patch("morse_ai.sync.psycopg.connect") as connect:
        tx = connect.return_value
        cursor = tx.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.rowcount = 1
        assert main() == 0
        assert "Analyses: 1 | New: 1" in capsys.readouterr().out
        article, analysis = cursor.executemany.call_args_list
        assert "news.articles" in article.args[0]
        assert "news.analyses" in analysis.args[0]
        assert analysis.args[1][0][:3] == ("url", "model", "v1")
        assert analysis.args[1][0][6:11] == (1, "CW", '["CW"]', 55, 20)
        cursor.executemany.side_effect = [None, psycopg.IntegrityError("secret")]
        assert main() == 1
        assert tx.__exit__.call_args.args[0] is psycopg.IntegrityError
        assert capsys.readouterr().out == ""


@pytest.mark.parametrize("legacy", [True, False])
def test_summary_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool) -> None:
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    path = tmp_path / "archive.db"
    monkeypatch.setattr(sys, "argv", ["morse_ai", "sync", "--summaries", "--db", str(path)])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE articles(url,source,title,published_at,collected_at)")
        db.execute("INSERT INTO articles VALUES ('url','test','title',null,'2026-01-01')")
        db.execute("""CREATE TABLE summaries(url,model,prompt_version,summary,body_chars,
            input_tokens,output_tokens,created_at)""")
        db.execute("""INSERT INTO summaries VALUES
            ('url','m','ko','ko',100,10,20,'2026-01-01'),
            ('url','m','failed',null,100,10,20,'2026-01-01')""")
        if not legacy:
            db.execute("ALTER TABLE summaries ADD COLUMN summary_en TEXT")
            db.execute("ALTER TABLE summaries ADD COLUMN body_source TEXT DEFAULT 'rss'")
            db.execute("""INSERT INTO summaries VALUES
                ('url','m','en',null,100,10,20,'2026-01-01','en','local'),
                ('url','m','both','ko',100,10,20,'2026-01-01','en','rss')""")
    with patch("morse_ai.sync.psycopg.connect") as connect:
        tx = connect.return_value
        cursor = tx.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.rowcount = 1
        assert main() == 0
        article, draft = cursor.executemany.call_args_list
        assert "news.articles" in article.args[0]
        assert "news.summaries" in draft.args[0]
        expected: list[tuple[str | None, str | None, str]] = [("ko", None, "rss")]
        if not legacy:
            expected.extend([(None, "en", "local"), ("ko", "en", "rss")])
        assert [row[3:6] for row in draft.args[1]] == expected
        cursor.executemany.side_effect = [None, psycopg.IntegrityError()]
        assert main() == 1
        assert tx.__exit__.call_args.args[0] is psycopg.IntegrityError
