import sys
import time
from pathlib import Path

import pytest

from ruledrift.experiment.sandbox import run, temporary_copy

PYTHON = Path(sys.executable).as_posix()


def script(folder: Path, body: str) -> str:
    (folder / "step.py").write_text(body, encoding="utf-8")
    return f'"{PYTHON}" step.py'


@pytest.mark.parametrize(("body", "status"), [("pass", "PASS"), ("raise SystemExit(1)", "FAIL")])
def test_exit_codes_zero_and_one_are_results(tmp_path, body, status):
    assert run(script(tmp_path, body), tmp_path, 30).status == status


def test_any_other_exit_code_is_an_error(tmp_path):
    result = run(script(tmp_path, "raise SystemExit(5)"), tmp_path, 30)
    assert (result.status, result.reason) == ("error", "exit code 5")


def test_unknown_program_is_an_error(tmp_path):
    result = run("ruledrift-no-such-program -q", tmp_path, 30)
    assert (result.status, result.reason) == ("error", "program not found: ruledrift-no-such-program")


def test_program_that_cannot_start_is_an_error(tmp_path):
    broken = tmp_path / ("broken.exe" if sys.platform == "win32" else "broken")
    broken.write_bytes(b"not a program")
    broken.chmod(0o755)

    result = run(f'"{broken.as_posix()}"', tmp_path, 30)

    assert (result.status, result.reason) == ("error", f"program could not start: {broken.as_posix()}")


def test_timeout_is_an_error_and_stops_child_processes(tmp_path):
    late = tmp_path / "late.txt"
    (tmp_path / "child.py").write_text(
        "import time\nfrom pathlib import Path\ntime.sleep(3)\nPath('late.txt').write_text('alive')\n",
        encoding="utf-8",
    )
    command = script(
        tmp_path,
        "import subprocess, sys, time\nsubprocess.Popen([sys.executable, 'child.py'])\ntime.sleep(60)\n",
    )

    started = time.monotonic()
    result = run(command, tmp_path, 1)

    assert (result.status, result.reason) == ("error", "timed out after 1s")
    assert time.monotonic() - started < 30
    time.sleep(4)
    assert not late.exists()


def test_programs_of_the_tool_environment_are_found_without_activation(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    assert run('pytest --version', tmp_path, 60).status == "PASS"


def test_copy_leaves_the_original_untouched(tmp_path):
    (tmp_path / "rules.py").write_bytes(b"a = 1\r\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "lib.js").write_text("x", encoding="utf-8")
    (tmp_path / ".git").mkdir()

    with temporary_copy(tmp_path) as copy:
        assert (copy / "rules.py").read_bytes() == b"a = 1\r\n"
        assert (copy / "node_modules" / "lib.js").is_file()
        assert not (copy / ".git").exists()
        (copy / "rules.py").write_bytes(b"a = 2\n")

    assert (tmp_path / "rules.py").read_bytes() == b"a = 1\r\n"
    assert not copy.exists()
