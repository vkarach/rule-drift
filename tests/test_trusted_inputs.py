import json
from pathlib import Path

import pytest
from test_changes import git, isolated_git, repo, write  # noqa: F401

from ruledrift import mcp_server, recommend
from ruledrift.cli import main
from ruledrift.config import load
from ruledrift.fix import loop, providers

RULE = 'def check(o):\n    return o.status == "paid" and o.total >= 100 and not o.hold\n'
COPY = RULE.replace("check", "verify")
LAX = "min_terms = 99\n"
NOTE = "ruledrift.toml differs from the base revision"


def check(path: Path, out: Path, *extra: str) -> tuple[int, dict]:
    code = main(["check", str(path), "--out", str(out), "--no-cache", *extra])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))


@pytest.fixture
def project(tmp_path) -> Path:
    folder = tmp_path / "p"
    folder.mkdir()
    return folder


def commit(folder: Path) -> None:
    git(folder, "add", "-A")
    git(folder, "commit", "-m", "config")


def test_mcp_and_fix_judge_changes_with_the_base_configuration(project, monkeypatch):
    repo(project, a=RULE)
    write(project / "b.py", COPY)
    write(project / "ruledrift.toml", LAX)

    _, data = mcp_server.check(str(project), base="HEAD")
    assert data["verdict"] == "BLOCKED"

    prompts = []
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(project / "fix.toml"))
    monkeypatch.setattr(providers, "get", lambda *args: lambda system, prompt: prompts.append(prompt) or "")
    assert main(["fix", str(project), "--provider", "claude-cli", "--tries", "1"]) == 1
    assert len(prompts) == 1 and "[RD003" in prompts[0]


def test_fix_uses_the_same_base_to_recheck_drift_after_an_answer(project):
    rule = "def allow(o):\n    return o.age >= 30 and o.income > 0\n"
    repo(project, a=rule, b=rule)
    write(project / "b.py", rule.replace("30", "35"))

    result = loop.repair(project, load(project), lambda system, prompt: "", tries=1, base="HEAD")

    assert not result.fixed
    assert [step.verdict for step in result.steps] == ["BLOCKED problems=1", "BLOCKED problems=1"]


@pytest.mark.parametrize(
    "content",
    [
        b"\x00\x00\xfe\xff" + COPY.encode("utf-32-be"),
        COPY.encode("utf-32-be"),
        COPY.encode("utf-32-le"),
        COPY.encode("utf-16-le"),
        COPY.encode("utf-16-be"),
    ],
    ids=["utf32-be-bom", "utf32-be", "utf32-le", "utf16-le", "utf16-be"],
)
def test_a_wide_encoded_file_is_not_a_pass(project, tmp_path, content):
    write(project / "a.py", RULE)
    (project / "b.py").write_bytes(content)

    code, report = check(project, tmp_path / "out")

    assert (code, report["unreadable"]) == (2, ["b.py"])


def test_a_utf8_file_with_a_nul_character_is_still_read(project, tmp_path):
    rule = 'export function {}(o) {{\n  return o.status === "paid" && o.total >= 100 && !o.hold;\n}}\n'
    write(project / "a.js", rule.format("check"))
    write(project / "b.js", 'const SEPARATOR = "\0";\n' + rule.format("verify"))

    code, report = check(project, tmp_path / "out")

    assert (code, report["unreadable"]) == (1, [])


def test_a_changed_config_is_noted_in_the_report(project, tmp_path):
    repo(project, a="def f(o):\n    while o.busy:\n        pass\n    return o.ready and o.paid\n")
    write(project / "ruledrift.toml", LAX)

    _, report = check(project, tmp_path / "out", "--base", "HEAD")

    assert len(report["analysis_notes"]) > 1
    assert report["analysis_notes"][0].startswith(NOTE)


def test_a_deleted_config_is_noted(project, tmp_path):
    repo(project, a=RULE)
    write(project / "ruledrift.toml", 'fail_on = "HIGH"\n')
    commit(project)
    (project / "ruledrift.toml").unlink()

    _, report = check(project, tmp_path / "out", "--base", "HEAD")

    assert report["analysis_notes"][0].startswith(NOTE)


def test_the_config_change_is_shown_in_the_console(project, tmp_path, capsys):
    repo(project, a=RULE)
    write(project / "ruledrift.toml", LAX)

    check(project, tmp_path / "out", "--base", "HEAD", "--format", "agent")

    assert NOTE in "".join(capsys.readouterr())


def test_line_endings_alone_are_not_a_config_change(project, tmp_path, capsys):
    repo(project, a=RULE)
    (project / "ruledrift.toml").write_bytes(b'fail_on = "HIGH"\nmin_terms = 2\n')
    commit(project)
    (project / "ruledrift.toml").write_bytes(b'fail_on = "HIGH"\r\nmin_terms = 2\r\n')

    _, report = check(project, tmp_path / "out", "--base", "HEAD")

    assert not any(NOTE in note for note in report.get("analysis_notes", []))
    assert NOTE not in "".join(capsys.readouterr())


def test_recommend_uses_the_config_of_the_base_revision(project, tmp_path, capsys):
    repo(project, a=RULE)
    write(project / "b.py", COPY)
    write(project / "ruledrift.toml", LAX)

    code = recommend.main([str(project), "--base", "HEAD", "--no-verify", "--out", str(tmp_path / "out")])

    assert code == 0
    assert json.loads((tmp_path / "out" / "recommendations.json").read_text(encoding="utf-8"))
    assert NOTE in capsys.readouterr().err
