import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from morse_ai.__main__ import main
from morse_ai.editor import authorized_bodies, summarize


def test_authorized_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dbfile = tmp_path / "archive.db"
    path = tmp_path / "bodies.jsonl"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    with closing(sqlite3.connect(dbfile)) as db, db:
        db.executescript("""
        CREATE TABLE articles(url,source,title);
        CREATE TABLE analyses(url,recommended,created_at);
        INSERT INTO articles VALUES ('https://example.org/a','arrl','CW'),
            ('https://example.org/b','arrl','News'),('https://example.org/c','arrl','Old');
        INSERT INTO analyses VALUES ('https://example.org/a',1,1),('https://example.org/b',1,1),
            ('https://example.org/c',0,1);
        """)
    rows = [
        dict(
            url=f"https://example.org/{name}",
            body="<script>private</script><p>" + "signal " * 50 + "</p>",
            kind="text/html",
            ai_authorized=name != "b",
        )
        for name in ["a", "b", "c", "unknown"]
    ]
    path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    argv = ["morse_ai", "summarize", "--db", str(dbfile), "--limit", "10"]
    with patch("morse_ai.editor.download") as fetch, patch("anthropic.Anthropic") as api:
        assert summarize(dbfile, 10, False) == 0
        assert "Selected: 0" in capsys.readouterr().out
        argv += ["--authorized-bodies", str(path), "--language", "en"]
        monkeypatch.setattr(sys, "argv", argv)
        assert main() == 0
        assert "Local bodies: 1" in capsys.readouterr().out
        api.assert_not_called()
        create = api.return_value.__enter__.return_value.messages.create
        message = create.return_value
        message.stop_reason = "end_turn"
        message.usage.input_tokens = 60
        message.usage.output_tokens = 12
        message.content = [
            SimpleNamespace(type="text", text='{"summary_en":"Radio news for operators."}')
        ]
        monkeypatch.setattr(sys, "argv", argv + ["--execute"])
        assert main() == 0
        assert main() == 0
        create.assert_called_once()
        assert "private" not in create.call_args.kwargs["messages"][0]["content"]
        fetch.assert_not_called()
        with closing(sqlite3.connect(dbfile)) as db:
            assert db.execute("select url,body_source from summaries").fetchall() == [
                ("https://example.org/a", "local")
            ]
        monkeypatch.setattr(sys, "argv", argv + ["--saved"])
        with pytest.raises(SystemExit):
            main()
        path.write_text("{}")
        assert summarize(dbfile, 1, True, body_file=path) == 1
        create.assert_called_once()


@pytest.mark.parametrize("value", ["true", 1, None])
def test_no_implicit_permission(tmp_path: Path, value: object) -> None:
    path = tmp_path / "bad.jsonl"
    url = "https://example.org/a"
    path.write_text(json.dumps({"url": url, "body": "sample " * 50, "ai_authorized": value}))
    with pytest.raises(ValueError):
        authorized_bodies(path, {url})


def test_duplicate_and_oversize(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "sample.jsonl"
    url = "https://example.org/a"
    record = json.dumps(dict(url=url, body="short", ai_authorized=True))
    path.write_text("\n" + record)
    assert not authorized_bodies(path, {url})
    path.write_text(record + "\n" + record)
    with pytest.raises(ValueError, match="duplicate"):
        authorized_bodies(path, {url})
    monkeypatch.setattr("morse_ai.editor.MAX_BYTES", 10)
    with pytest.raises(ValueError, match="Oversized"):
        authorized_bodies(path, {url})
