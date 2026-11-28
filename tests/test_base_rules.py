import json
from pathlib import Path

import pytest
from test_changes import git, isolated_git, repo, write  # noqa: F401

from ruledrift import adapters
from ruledrift.cli import main
from ruledrift.model import Fragment, Location

READY = ("attr", "$0", "ready")
FREE = ("not", ("attr", "$0", "hold"))
TREES = {"ready": ("and", READY, FREE), "labelled": ("and", READY, FREE, ("attr", "$0", "label"))}


@pytest.fixture(autouse=True)
def one_rule_per_line(monkeypatch):
    def extract(language, file, tree, source, **kwargs):
        return [
            Fragment(language, Location(file, number, number), (0, 0), "", "accept", TREES[words[1]], (("$0", "o"),), "")
            for number, words in enumerate((line.split() for line in source.decode().splitlines()), 1)
            if words[:1] == ["rule"]
        ]

    monkeypatch.setattr(adapters, "extract", extract)


@pytest.fixture
def project(tmp_path) -> Path:
    folder = tmp_path / "p"
    folder.mkdir()
    return folder


def check(project: Path, *extra: str, target: str = "") -> tuple[int, list[dict]]:
    out = project.parent / "out"
    code = main(["check", str(project / target), "--out", str(out), "--no-cache", *extra])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))["findings"]


def summary(findings: list[dict]) -> list[tuple[str, bool]]:
    return [(f["rule"], f["introduced_by_patch"]) for f in findings]


def test_added_copy_of_an_existing_rule_names_where_it_lives(project):
    repo(project, old="rule ready\n")
    write(project / "new.py", "rule ready\n")
    code, findings = check(project, "--base", "HEAD")
    assert code == 1
    assert summary(findings) == [("RD003", True)]
    assert findings[0]["risk"] == "MEDIUM"
    assert findings[0]["hint"].startswith("Extract shared rule from old.py:1 and call it from new.py:1")


def test_third_copy_is_also_an_added_copy(project):
    repo(project, a="rule ready\n", b="rule ready\n")
    write(project / "c.py", "rule ready\n")
    assert summary(check(project, "--base", "HEAD")[1]) == [("RD003", True)]


def test_copy_added_next_to_an_edited_original_is_not_described_as_drift(project):
    repo(project, a="rule ready\n")
    write(project / "a.py", "rule ready  # edited\n")
    write(project / "b.py", "rule ready\n")
    findings = check(project, "--base", "HEAD")[1]
    assert summary(findings) == [("RD003", True)]
    assert "drift" not in findings[0]["hint"].lower()
    assert findings[0]["hint"].startswith("Extract")


def test_editing_one_of_two_copies_adds_nothing(project):
    repo(project, a="rule ready\n", b="rule ready\n")
    write(project / "b.py", "rule ready  # edited\n")
    assert summary(check(project, "--base", "HEAD")[1]) == [("RD001", True)]


def test_moving_a_copy_to_another_file_adds_nothing(project):
    repo(project, a="rule ready\n", b="rule ready\n")
    (project / "b.py").unlink()
    write(project / "c.py", "x = 1\nrule ready\n")
    assert summary(check(project, "--base", "HEAD")[1]) == [("RD001", True)]


def test_rule_written_twice_by_the_patch_is_a_new_duplicate(project):
    repo(project)
    write(project / "a.py", "rule ready\nrule ready\n")
    assert summary(check(project, "--base", "HEAD")[1]) == [("RD001", True)]


def test_drifted_copy_stays_drift(project):
    repo(project, a="rule ready\n")
    write(project / "b.py", "rule labelled\n")
    assert summary(check(project, "--base", "HEAD")[1]) == [("RD002", True)]


def test_untouched_copies_stay_older_findings(project):
    repo(project, a="rule ready\n", b="rule ready\n")
    code, findings = check(project, "--base", "HEAD")
    assert code == 0
    assert summary(findings) == [("RD001", False)]


def test_excluded_files_of_the_base_are_not_existing_copies(project):
    write(project / "ruledrift.toml", 'exclude = ["legacy/"]\n')
    repo(project, **{"legacy/a": "rule ready\n"})
    write(project / "b.py", "rule ready\nrule ready\n")
    assert summary(check(project, "--base", "HEAD")[1]) == [("RD001", True)]


def test_project_inside_a_repository_is_compared_with_its_own_files(project):
    repo(project, **{"service/a": "rule ready\n", "other": "rule ready\nrule ready\n"})
    write(project / "service" / "b.py", "rule ready\n")
    assert summary(check(project, "--base", "HEAD", target="service")[1]) == [("RD003", True)]


def test_single_file_is_compared_with_its_base_version(project):
    repo(project, a="rule ready\n", b="rule ready\n")
    write(project / "a.py", "rule ready\nrule ready\n")
    assert summary(check(project, "--base", "HEAD", target="a.py")[1]) == [("RD003", True)]


def test_ignored_finding_does_not_fail_the_check(project):
    write(project / "a.py", "rule ready\nrule ready\n")
    found = check(project)[1][0]["id"]
    write(project / "ruledrift.toml", f'ignore = ["{found}"]\n')
    code, findings = check(project)
    assert code == 0
    assert [f["ignored"] for f in findings] == [True]
