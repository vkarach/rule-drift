import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

NOT_COPIED = (".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruledrift_cache", "ruledrift-out")
# what interpreters and test runners need to start; anything else may hold a secret
BASE_VARIABLES = frozenset("""
    PATH HOME USERPROFILE HOMEDRIVE HOMEPATH TEMP TMP TMPDIR LANG LC_ALL LC_CTYPE TZ VIRTUAL_ENV
    SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES
    PROGRAMFILES(X86) NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE OS
""".split())


@dataclass(frozen=True)
class RunResult:
    status: str  # PASS | FAIL | error
    reason: str = ""  # set for errors, must stay free of paths and durations


@contextmanager
def temporary_copy(root: Path) -> Iterator[Path]:
    # a process that outlived its timeout may still hold a file on Windows
    with tempfile.TemporaryDirectory(prefix="ruledrift-", ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / "project"
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns(*NOT_COPIED))
        yield copy


def run(command: str, cwd: Path, timeout: float, passed: Collection[str] = ()) -> RunResult:
    # exit code 0 is PASS and 1 is FAIL, as in pytest and node --test; anything else is an error
    argv = shlex.split(command)
    env = _environment(passed)
    program = shutil.which(argv[0], path=env["PATH"])
    if program is None:
        return RunResult("error", f"program not found: {argv[0]}")
    try:
        process = subprocess.Popen(
            [program, *argv[1:]],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:  # the system message differs between platforms and locales
        return RunResult("error", f"program could not start: {argv[0]}")
    try:
        code = process.wait(timeout)
    except subprocess.TimeoutExpired:
        return RunResult("error", f"timed out after {timeout:g}s")
    finally:
        if process.poll() is None:
            _kill_tree(process)
    if code in (0, 1):
        return RunResult("PASS" if code == 0 else "FAIL")
    return RunResult("error", f"exit code {code}")


def _environment(passed: Collection[str]) -> dict[str, str]:
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])
    wanted = BASE_VARIABLES.union(name.upper() if os.name == "nt" else name for name in passed)
    kept = {name: value for name, value in os.environ.items() if name in wanted}
    return {**kept, "PATH": path, "PYTHONDONTWRITEBYTECODE": "1"}


def _kill_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        taskkill = Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"
        subprocess.run([taskkill, "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()
