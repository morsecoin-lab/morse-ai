from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from morse_ai import pipeline
from morse_ai.editor import summarize


def test_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MORSE_PIPELINE_ENABLED", raising=False)
    assert pipeline.handler({"execute": True}, Mock()) == {"status": "disabled"}
    monkeypatch.setenv("MORSE_PIPELINE_ENABLED", "true")
    monkeypatch.delenv("NEWS_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="credentials"):
        pipeline.handler({}, Mock())


def test_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MORSE_PIPELINE_ENABLED", "true")
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    monkeypatch.setattr(pipeline, "gettempdir", lambda: str(tmp_path))
    ctx = Mock()
    ctx.get_remaining_time_in_millis.return_value = 900000
    with (
        patch(
            "morse_ai.rss.download",
            return_value=(
                b'<rss version="2.0"><channel><item><title>CW</title>'
                b"<link>https://example.org/a</link></item></channel></rss>",
                "https://example.org",
            ),
        ),
        patch("morse_ai.pipeline.sync", return_value=0) as sync,
        patch("morse_ai.pipeline.classify", return_value=0) as classify,
        patch("morse_ai.pipeline.summarize", return_value=0) as summarize,
        patch("morse_ai.pipeline.psycopg.connect") as connect,
    ):
        connect.return_value.__enter__.return_value.execute.return_value = [
            ("https://example.org/a",)
        ]
        assert pipeline.handler({}, ctx) == {"status": "completed"}
        assert sync.call_count == 3
        assert classify.call_args.kwargs["cloud"]
        assert summarize.call_args.kwargs["recommended_urls"] == {"https://example.org/a"}
        assert summarize.call_args.kwargs["cloud"]
        classify.return_value = 1
        with pytest.raises(RuntimeError):
            pipeline.handler({}, ctx)
        assert sync.call_count == 6
        assert summarize.call_count == 1
        sync.return_value = 1
        with pytest.raises(RuntimeError):
            pipeline.handler({}, ctx)
        assert classify.call_count == 2
        ctx.get_remaining_time_in_millis.return_value = 100
        with pytest.raises(RuntimeError, match="TimeoutError"):
            pipeline.handler({}, ctx)


def test_cold_recommendations(tmp_path: Path) -> None:
    import sqlite3
    from contextlib import closing

    path = tmp_path / "cold.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE articles(url,source,title)")
        db.execute("INSERT INTO articles VALUES ('a','arrl','CW'),('b','arrl','Other')")
    with patch("morse_ai.cloud.check", return_value={}) as check:
        assert summarize(path, 5, False, cloud=True, recommended_urls={"a"}) == 0
        check.assert_called_once_with({"a": "both"})
