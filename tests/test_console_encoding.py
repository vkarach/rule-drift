import io
import sys

import pytest
from test_base_rules import one_rule_per_line, project  # noqa: F401
from test_changes import write

from ruledrift.cli import main

CYRILLIC = "правило.py"


@pytest.fixture
def legacy_console(monkeypatch):
    def run(*args: str) -> tuple[int, str, str]:
        # a redirected stream on Windows uses the ANSI code page; patched here because pytest resets it per phase
        streams = [io.TextIOWrapper(io.BytesIO(), encoding="cp1252") for _ in range(2)]
        monkeypatch.setattr(sys, "stdout", streams[0])
        monkeypatch.setattr(sys, "stderr", streams[1])
        code = main(list(args))
        for stream in streams:
            stream.flush()
        return code, *(stream.buffer.getvalue().decode("utf-8") for stream in streams)

    return run


def test_output_is_utf8_whatever_the_console_encoding_is(project, legacy_console):
    write(project / CYRILLIC, "rule ready\n")
    write(project / "b.py", "rule ready\n")
    code, out, _ = legacy_console("check", str(project), "--out", str(project.parent / "out"), "--no-cache")
    assert code == 1
    assert f"{CYRILLIC}:1" in out


def test_error_messages_are_utf8_too(tmp_path, legacy_console):
    code, _, err = legacy_console("check", str(tmp_path / CYRILLIC))
    assert code == 2
    assert CYRILLIC in err
