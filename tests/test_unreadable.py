import json
import os
import subprocess
from pathlib import Path

import pytest
from test_base_rules import one_rule_per_line, project, summary  # noqa: F401
from test_changes import git, isolated_git, repo, write  # noqa: F401

from ruledrift.cli import main

EVERYONE = "*S-1-1-0"


def set_readable(path: Path, readable: bool) -> None:
    if os.name != "nt":
        path.chmod((0o755 if path.is_dir() else 0o644) if readable else 0)
        return
    change = ["/remove:d", EVERYONE] if readable else ["/deny", f"{EVERYONE}:(RD)"]
    subprocess.run(["icacls", str(path), *change], check=True, capture_output=True)


@pytest.fixture
def deny():
    denied: list[Path] = []

    def forbid(path: Path) -> None:
        set_readable(path, False)
        denied.append(path)
        try:
            next(path.iterdir(), None) if path.is_dir() else path.read_bytes()
        except PermissionError:
            return
        pytest.skip("this user can read files without permission")

    yield forbid
    for path in denied:
        set_readable(path, True)


def check(project: Path, *extra: str) -> tuple[int, dict]:
    out = project.parent / "out"
    code = main(["check", str(project), "--out", str(out), *extra])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))


def test_other_files_are_still_checked(project, deny, capsys):
    write(project / "a.py", "rule ready\n")
    write(project / "b.py", "x = 1\n")
    write(project / "c.py", "rule ready\n")
    deny(project / "b.py")
    code, report = check(project)
    assert code == 2
    assert report["unreadable"] == ["b.py"]
    assert summary(report["findings"]) == [("RD001", False)]
    assert "cannot read b.py: Permission denied" in capsys.readouterr().err


def test_clean_result_with_an_unreadable_file_is_not_a_pass(project, deny, capsys):
    write(project / "a.py", "x = 1\n")
    write(project / "b.py", "x = 1\n")
    deny(project / "b.py")
    assert check(project)[0] == 2
    output = capsys.readouterr().out
    assert output.startswith("INCOMPLETE CHECK, not a pass: 1 path could not be read\n")
    assert "  cannot read: b.py" in output


def test_every_unreadable_file_is_listed(project, deny, capsys):
    for name in ("c.py", "a.py", "b.py"):
        write(project / name, "x = 1\n")
    deny(project / "c.py")
    deny(project / "a.py")
    assert check(project)[1]["unreadable"] == ["a.py", "c.py"]
    assert "2 paths could not be read" in capsys.readouterr().out


def test_unreadable_folder_is_not_silently_skipped(project, deny):
    write(project / "a.py", "x = 1\n")
    write(project / "pkg" / "secret" / "b.py", "x = 1\n")
    deny(project / "pkg" / "secret")
    code, report = check(project)
    assert code == 2
    assert report["unreadable"] == ["pkg/secret/"]


def test_excluded_folder_may_be_unreadable(project, deny):
    write(project / "ruledrift.toml", 'exclude = ["secret/"]\n')
    write(project / "secret" / "b.py", "x = 1\n")
    write(project / "a.py", "x = 1\n")
    deny(project / "secret")
    code, report = check(project)
    assert code == 0
    assert report["unreadable"] == []


def test_unreadable_file_is_checked_again_once_it_can_be_read(project, deny):
    write(project / "a.py", "rule ready\nrule ready\n")
    deny(project / "a.py")
    assert check(project)[0] == 2
    set_readable(project / "a.py", True)
    assert check(project)[0] == 1


def test_base_comparison_continues_past_an_unreadable_file(project, deny):
    repo(project, a="rule ready\n", b="x = 1\n")
    write(project / "b.py", "x = 2\n")
    write(project / "c.py", "rule ready\n")
    deny(project / "b.py")
    code, report = check(project, "--base", "HEAD")
    assert code == 2
    assert report["unreadable"] == ["b.py"]
    assert summary(report["findings"]) == [("RD003", True)]


def test_base_comparison_continues_past_an_unreadable_folder(project, deny):
    repo(project, **{"a": "rule ready\n", "secret/b": "rule ready\n"})
    write(project / "secret" / "b.py", "x = 2\n")
    write(project / "c.py", "rule ready\n")
    deny(project / "secret")
    code, report = check(project, "--base", "HEAD")
    assert code == 2
    assert report["unreadable"] == ["secret/"]
    assert summary(report["findings"]) == [("RD003", True)]


def test_copy_in_an_unreadable_file_is_not_counted_in_the_base(project, deny):
    repo(project, a="rule ready\n", b="rule ready\n")
    write(project / "c.py", "rule ready\n")
    deny(project / "b.py")
    assert summary(check(project, "--base", "HEAD")[1]["findings"]) == [("RD003", True)]


def test_incomplete_report_is_still_reproducible(project, deny, capsys):
    write(project / "a.py", "x = 1\n")
    deny(project / "a.py")
    assert check(project, "--verify-repro")[0] == 2
    assert "reproducible: report.json sha256" in capsys.readouterr().out
