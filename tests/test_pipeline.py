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


@pytest.mark.parametrize("mode", ["headline", "both"])
def test_timeout_after_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    import sqlite3
    from contextlib import closing

    from morse_ai.classifier import classify

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    path = tmp_path / "db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE articles(url,source,title,published_at)")
        db.execute("INSERT INTO articles VALUES ('a','rsgb','CW',null)")
    guard = Mock(side_effect=[None, TimeoutError("secret")])
    with (
        patch("anthropic.Anthropic") as client,
        patch("morse_ai.editor.bodies", return_value={"a": "news" * 100}),
        patch("morse_ai.cloud.psycopg.connect") as connect,
    ):
        execute = connect.return_value.__enter__.return_value.execute
        execute.return_value.fetchall.return_value = [("a", mode)]
        with pytest.raises(TimeoutError):
            if mode == "headline":
                classify(path, 1, True, cloud=True, before_call=guard)
            else:
                summarize(path, 1, True, cloud=True, before_call=guard, recommended_urls={"a"})
        client.return_value.__enter__.return_value.messages.create.assert_not_called()
        _, reserve, cancel = execute.call_args_list
        assert "reserve_guarded" in reserve.args[0]
        assert "cancel_unsent" in cancel.args[0]
        assert reserve.args[1][-1] == cancel.args[1][0]


def test_checkpoint_masks_no_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MORSE_PIPELINE_ENABLED", "true")
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    monkeypatch.setattr(pipeline, "gettempdir", lambda: str(tmp_path))
    ctx = Mock()
    ctx.get_remaining_time_in_millis.return_value = 900000
    with (
        patch("morse_ai.pipeline.collect", return_value=0),
        patch("morse_ai.pipeline.classify", side_effect=TimeoutError("private")),
        patch("morse_ai.pipeline.sync", side_effect=[0, 1]),
        pytest.raises(RuntimeError) as exc,
    ):
        pipeline.handler({}, ctx)
    assert str(exc.value) == "Pipeline failed (TimeoutError -> RuntimeError)"


def test_lambda_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "test")
    monkeypatch.setenv("NEWS_DATABASE_URL", "old")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("MORSE_PIPELINE_ENABLED", raising=False)
    with patch("morse_ai.pipeline.boto3.client") as client:
        assert pipeline.handler({}, Mock()) == {"status": "disabled"}
        client.assert_not_called()
        monkeypatch.setenv("MORSE_PIPELINE_ENABLED", "true")
        get = client.return_value.get_parameters
        for value in ("first", "rotated"):
            get.return_value = {
                "Parameters": [
                    {"Type": "SecureString", "Name": name, "Value": value + key}
                    for name, key in reversed(pipeline.PARAMETERS.items())
                ]
            }
            with pytest.raises(TimeoutError), pipeline.credentials():
                assert os.environ["NEWS_DATABASE_URL"] == value + "NEWS_DATABASE_URL"
                assert os.environ["ANTHROPIC_API_KEY"] == value + "ANTHROPIC_API_KEY"
                raise TimeoutError()
            assert os.getenv("NEWS_DATABASE_URL") == "old"
            assert "ANTHROPIC_API_KEY" not in os.environ
        get.assert_called_with(Names=list(pipeline.PARAMETERS), WithDecryption=True)
        client.assert_called_with("ssm", region_name="ap-northeast-2")


def test_lambda_rejects_invalid_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "test")
    monkeypatch.setenv("MORSE_PIPELINE_ENABLED", "true")
    with patch("morse_ai.pipeline.boto3.client") as client, patch("morse_ai.pipeline.run") as run:
        get = client.return_value.get_parameters
        get.side_effect = [
            {"Parameters": []},
            {
                "Parameters": [
                    {"Name": name, "Value": "plain", "Type": "String"}
                    for name in pipeline.PARAMETERS
                ]
            },
            RuntimeError("private"),
        ]
        for _ in range(3):
            with pytest.raises(RuntimeError) as err:
                pipeline.handler({}, Mock())
            assert "private" not in str(err.value)
        run.assert_not_called()


def test_connection_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    monkeypatch.setenv("MORSE_PIPELINE_ENABLED", "true")
    with (
        patch("morse_ai.pipeline.psycopg.connect") as connect,
        patch("morse_ai.pipeline.run") as run,
    ):
        db = connect.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = ("morse_news_ingest", 0)
        assert pipeline.connection_check({}, Mock()) == {"status": "connected"}
        assert db.read_only is True
        db.execute.return_value.fetchone.return_value = ("wrong", 0)
        with pytest.raises(RuntimeError, match="Connection check failed"):
            pipeline.connection_check({}, Mock())
        run.assert_not_called()
