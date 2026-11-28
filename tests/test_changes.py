import json
import os
import subprocess
from pathlib import Path

import pytest

from ruledrift import changes, detect
from ruledrift.cli import main
from ruledrift.model import Finding, Fragment, Location

CODE = "a = 1\nok = (\n    x.ready\n    and not x.hold\n    and x.label\n)\nb = 2\n"


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


def git(folder: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], cwd=folder, check=True, capture_output=True)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def repo(folder: Path, **files: str) -> Path:
    git(folder, "init", "-q")
    for name, text in files.items():
        write(folder / f"{name}.py", text)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "--allow-empty", "-m", "base")
    return folder


def copy(file: str, start: int, end: int | None = None) -> Fragment:
    loc = Location(file, start, end or start)
    return Fragment("python", loc, (0, 0), "", "accept", ("name", "$0"), (("$0", "x"),), "x")


def touched(folder: Path, fragment: Fragment) -> bool:
    commit = changes.resolve(folder, "HEAD")
    return changes.touches(changes.changed_lines(folder, commit), [fragment])


def test_edited_line_is_touched_and_others_are_not(tmp_path):
    repo(tmp_path, app="a = 1\nb = 2\nc = 3\n")
    write(tmp_path / "app.py", "a = 1\nb = 20\nc = 3\n")
    assert touched(tmp_path, copy("app.py", 2))
    assert not touched(tmp_path, copy("app.py", 1))
    assert not touched(tmp_path, copy("app.py", 3))


def test_every_line_of_an_untracked_file_is_touched(tmp_path):
    repo(tmp_path)
    write(tmp_path / "new copy.py", "a = 1\n")
    assert touched(tmp_path, copy("new copy.py", 1))


def test_staged_new_file_is_touched(tmp_path):
    repo(tmp_path)
    write(tmp_path / "new.py", "a = 1\n")
    git(tmp_path, "add", "new.py")
    assert touched(tmp_path, copy("new.py", 1))


def test_line_removed_inside_a_condition_touches_it(tmp_path):
    repo(tmp_path, app=CODE)
    write(tmp_path / "app.py", CODE.replace("    and x.label\n", ""))
    assert touched(tmp_path, copy("app.py", 2, 5))


def test_moved_file_without_edits_is_not_touched(tmp_path):
    repo(tmp_path, app=CODE)
    git(tmp_path, "mv", "app.py", "moved.py")
    assert not touched(tmp_path, copy("moved.py", 2, 6))


def test_windows_line_endings_alone_do_not_touch_a_line(tmp_path):
    repo(tmp_path, app="a = 1\nb = 2\nc = 3\n")
    (tmp_path / "app.py").write_bytes(b"a = 1\r\nb = 20\r\nc = 3\r\n")
    assert touched(tmp_path, copy("app.py", 2))
    assert not touched(tmp_path, copy("app.py", 1))
    assert not touched(tmp_path, copy("app.py", 3))


def test_paths_are_relative_to_a_project_inside_the_repository(tmp_path):
    repo(tmp_path, **{"service/app": "a = 1\n", "other": "a = 1\n"})
    write(tmp_path / "service" / "app.py", "a = 2\n")
    assert touched(tmp_path / "service", copy("app.py", 1))


def test_non_ascii_file_name_is_matched(tmp_path):
    name = "правило"
    repo(tmp_path, **{name: "a = 1\n"})
    write(tmp_path / f"{name}.py", "a = 2\n")
    assert touched(tmp_path, copy(f"{name}.py", 1))


def finding(name: str, file: str) -> Finding:
    return Finding(id=name, rule="RD001", risk="MEDIUM", locations=(copy(file, 1),))


def check(monkeypatch, project: Path, out: Path, found: list[Finding], *extra: str) -> int:
    monkeypatch.setattr(detect, "detect", lambda fragments, min_terms, **_: found)
    return main(["check", str(project), "--out", str(out), "--base", "HEAD", *extra])


def test_older_findings_do_not_fail_the_check(tmp_path, monkeypatch, capsys):
    project = tmp_path / "p"
    project.mkdir()
    repo(project, old="a = 1\n")
    assert check(monkeypatch, project, tmp_path / "out", [finding("old", "old.py")]) == 0
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert report["risk"] == "LOW"
    assert report["findings"][0]["introduced_by_patch"] is False
    assert len(report["base"]) == 40
    assert "older findings, not part of the verdict:" in capsys.readouterr().out


def test_finding_in_new_code_is_introduced_and_fails(tmp_path, monkeypatch):
    project = tmp_path / "p"
    project.mkdir()
    repo(project, old="a = 1\n")
    write(project / "new.py", "a = 1\n")
    found = [finding("old", "old.py"), finding("new", "new.py")]
    assert check(monkeypatch, project, tmp_path / "out", found) == 1
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert [f["introduced_by_patch"] for f in report["findings"]] == [False, True]


@pytest.mark.parametrize("rev", ["no-such-branch", "--output=x"])
def test_unknown_revision_is_tool_error(tmp_path, capsys, rev):
    repo(tmp_path, app="a = 1\n")
    assert main(["check", str(tmp_path), "--out", str(tmp_path / "out"), f"--base={rev}"]) == 2
    assert rev in capsys.readouterr().err


def test_base_outside_a_repository_is_tool_error(tmp_path, capsys):
    write(tmp_path / "app.py", "a = 1\n")
    assert main(["check", str(tmp_path), "--out", str(tmp_path / "out"), "--base", "HEAD"]) == 2
    assert "git" in capsys.readouterr().err


def test_second_run_uses_the_same_base(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    repo(project, app="a = 1\n")
    args = ["check", str(project), "--out", str(tmp_path / "out"), "--base", "HEAD", "--verify-repro"]
    assert main(args) == 0
