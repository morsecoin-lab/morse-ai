from unittest.mock import patch

import psycopg
import pytest

from morse_ai.cloud import check


def test_cloud_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEWS_DATABASE_URL", "fake")
    assert not check({})
    with patch("morse_ai.cloud.psycopg.connect") as connect:
        execute = connect.return_value.__enter__.return_value.execute
        execute.return_value.fetchall.side_effect = [
            [("a", "skip"), ("b", "en")],
            [("b", "en")],
            [("b", "limit")],
            [("b", "missing")],
            [("b", "bad")],
            psycopg.OperationalError(),
        ]
        modes = {"a": "ko", "b": "both"}
        assert check(modes) == {"b": "en"}
        assert check({"b": "both"}, reserve=True) == {"b": "en"}
        assert not check({"b": "en"}, reserve=True)
        with pytest.raises(ValueError):
            check(modes, reserve=True)
        for _ in range(3):
            with pytest.raises(ValueError):
                check(modes)
