"""With --base, a patch is judged by the ruledrift.toml it started from: it cannot relax its own gate."""
import json
from pathlib import Path

import pytest
from test_changes import git, isolated_git, write  # noqa: F401

from ruledrift.cli import main

RULE = "def can_dispatch(o):\n    return o.ready and not o.hold\n"
COPY = "def batch(o):\n    return o.ready and not o.hold\n"


@pytest.fixture
def patched(tmp_path) -> Path:
    """A base with one rule; the working tree adds a copy of it."""
    folder = tmp_path / "p"
    write(folder / "dispatch.py", RULE)
    git(folder, "init", "-q")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "base")
    write(folder / "batch.py", COPY)
    return folder


def check(folder: Path, *extra: str) -> tuple[int, dict]:
    out = folder.parent / "out"
    code = main(["check", str(folder), "--out", str(out), "--no-cache", "--base", "HEAD", *extra])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("settings", [
    'fail_on = "HIGH"\n',
    "min_terms = 99\n",
    'exclude = ["batch.py"]\n',
    'include = ["*.txt"]\n',
])
def test_patch_cannot_relax_the_config(patched, settings, capsys):
    write(patched / "ruledrift.toml", settings)
    code, report = check(patched)
    assert code == 1
    assert [f["rule"] for f in report["findings"]] == ["RD003"]
    assert any("ruledrift.toml changed since HEAD" in note for note in report.get("analysis_notes", []))
    assert "ruledrift.toml changed since HEAD" in capsys.readouterr().err


def test_patch_cannot_ignore_its_own_finding(patched):
    _, report = check(patched)
    write(patched / "ruledrift.toml", f'ignore = ["{report["findings"][0]["id"]}"]\n')
    code, report = check(patched)
    assert (code, report["findings"][0]["ignored"]) == (1, False)


def test_config_from_the_base_still_applies(patched):
    write(patched / "ruledrift.toml", 'fail_on = "HIGH"\n')
    git(patched, "add", "ruledrift.toml")
    git(patched, "commit", "-q", "-m", "relax")
    code, report = check(patched)
    assert code == 0
    assert not any("changed since" in note for note in report.get("analysis_notes", []))


def test_explicit_config_is_used_as_given(patched, tmp_path):
    settings = tmp_path / "strict.toml"
    write(settings, 'fail_on = "HIGH"\n')
    code, _ = check(patched, "--config", str(settings))
    assert code == 0
