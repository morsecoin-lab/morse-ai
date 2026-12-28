import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from morse_ai.__main__ import main
from morse_ai.costs import report
from morse_ai.editor import clean_body, summarize


@pytest.fixture
def dbfile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    path = tmp_path / "feed.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
        CREATE TABLE articles(url,source,title);
        CREATE TABLE analyses(url,recommended,created_at);
        INSERT INTO articles VALUES ('https://example.org/a','rsgb','CW'),
            ('https://example.org/b','rsgb','News'),('https://example.org/c','rsgb','Old');
        INSERT INTO analyses VALUES ('https://example.org/a',1,1),('https://example.org/b',1,1),
            ('https://example.org/c',1,1),('https://example.org/c',0,2);
        """)
    return path


def test_clean() -> None:
    assert clean_body("<script>bad</script><p> CW </p><footer>ad</footer>", "text/html") == "CW"
    assert clean_body(" <radio> ", "text/plain") == "<radio>"
    assert not clean_body("ignore", "audio/mpeg")


@pytest.mark.parametrize("valid", [True, False])
def test_summary(dbfile: Path, monkeypatch: pytest.MonkeyPatch, valid: bool) -> None:
    body = "signal " * 2000
    feed = f"""<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
    <channel><item><link>https://example.org/a</link>
    <content:encoded><![CDATA[<p>{body}</p>]]></content:encoded></item>
    <item><link>https://example.org/b</link><description>{body}</description></item>
    <item><link>https://example.org/c</link>
    <content:encoded>{body}</content:encoded></item></channel></rss>"""
    monkeypatch.setattr(sys, "argv", ["morse_ai", "summarize", "--db", str(dbfile)])
    with (
        patch("morse_ai.editor.download", return_value=(feed.encode(), "https://example.org/")),
        patch("anthropic.Anthropic") as api,
    ):
        assert main() == 0
        api.assert_not_called()
        create = api.return_value.__enter__.return_value.messages.create
        msg = create.return_value
        msg.stop_reason = "end_turn"
        msg.usage.input_tokens = 120
        msg.usage.output_tokens = 23
        summary = "아마추어 무선 신호 실습을 진행합니다." if valid else ""
        msg.content = [SimpleNamespace(type="text", text=json.dumps({"summary": summary}))]
        assert summarize(dbfile, 10, True) == int(not valid)
        assert summarize(dbfile, 10, True) == 0
        create.assert_called_once()
        payload = json.loads(create.call_args.kwargs["messages"][0]["content"])
        assert payload["truncated"] and len(payload["body"]) == 12000
    with closing(sqlite3.connect(dbfile)) as db:
        assert db.execute(
            "select url,summary,input_tokens,output_tokens from summaries"
        ).fetchall() == [("https://example.org/a", summary or None, 120, 23)]
        db.execute("DROP TABLE analyses")
    assert report(dbfile) == 0


def test_errors(dbfile: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert summarize(dbfile, 1, True) == 1
    assert summarize(Path("absent"), 1, False) == 1
    with patch("morse_ai.editor.download", side_effect=ValueError):
        assert summarize(dbfile, 1, False) == 1
    monkeypatch.setattr(sys, "argv", ["morse_ai", "summarize", "--limit", "0"])
    with pytest.raises(SystemExit):
        main()
