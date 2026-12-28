import subprocess
import sys
from importlib.metadata import version

import pytest


@pytest.mark.parametrize("flag", ["--help", "--version"])
def test_cli(flag: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "morse_ai", flag], capture_output=True, text=True, check=True
    )
    expected = version("morse-ai") if flag == "--version" else "Morse AI"
    assert expected in result.stdout
