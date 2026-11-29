import hashlib
import json
from pathlib import Path

import pytest
from test_changes import git, isolated_git, repo, write  # noqa: F401

from ruledrift.cli import main

RULE = 'def check(o):\n    return o.status == "paid" and o.total >= 100 and not o.hold\n'
LAX = "min_terms = 99\n"


def check(path: Path, out: Path, *extra: str) -> tuple[int, dict]:
    code = main(["check", str(path), "--out", str(out), *extra])
    return code, json.loads((out / "report.json").read_text(encoding="utf-8"))


@pytest.fixture
def project(tmp_path) -> Path:
    folder = tmp_path / "p"
    folder.mkdir()
    return folder


def copies(folder: Path) -> None:
    write(folder / "a.py", RULE)
    write(folder / "b.py", RULE.replace("check", "verify"))


def test_cache_is_kept_outside_the_checked_folder(project, tmp_path):
    copies(project)
    check(project, tmp_path / "out")

    assert sorted(p.name for p in project.iterdir()) == ["a.py", "b.py"]


def test_a_cache_planted_in_the_checked_folder_is_not_read(project, tmp_path, monkeypatch):
    copies(project)
    # build a self-consistent cache that says the files hold no rules, then plant it
    monkeypatch.setenv("RULEDRIFT_CACHE_DIR", str(tmp_path / "forged"))
    check(project, tmp_path / "out")
    [forged] = (tmp_path / "forged").rglob("fragments.json")
    data = json.loads(forged.read_text(encoding="utf-8"))
    for entry in data["files"].values():
        entry["fragments"] = []
        body = {key: value for key, value in entry.items() if key != "checksum"}
        entry["checksum"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    write(project / ".ruledrift_cache" / "fragments.json", json.dumps(data))
    monkeypatch.setenv("RULEDRIFT_CACHE_DIR", str(tmp_path / "clean"))

    code, report = check(project, tmp_path / "out")

    assert (code, [f["rule"] for f in report["findings"]]) == (1, ["RD001"])


def test_a_cache_folder_inside_the_checked_folder_is_not_used(project, tmp_path, monkeypatch, capsys):
    copies(project)
    monkeypatch.setenv("RULEDRIFT_CACHE_DIR", str(project / "cache"))
    check(project, tmp_path / "out")

    assert not (project / "cache").exists()
    assert "cache not saved" in capsys.readouterr().err


def test_two_projects_do_not_share_a_cache(tmp_path, capsys):
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        copies(tmp_path / name)
        check(tmp_path / name, tmp_path / "out")

    assert "cache: 0 files reused, 2 parsed" in capsys.readouterr().err.splitlines()[-1]


@pytest.mark.parametrize("setting", [LAX, 'exclude = ["b.py"]\n', 'fail_on = "CRITICAL"\n'])
def test_a_patch_cannot_relax_the_config_it_is_judged_by(project, tmp_path, setting):
    repo(project, a=RULE)
    write(project / "b.py", RULE.replace("check", "verify"))
    write(project / "ruledrift.toml", setting)

    code, report = check(project, tmp_path / "out", "--base", "HEAD")

    assert code == 1
    assert [f["rule"] for f in report["findings"]] == ["RD003"]
    assert any("ruledrift.toml differs from the base revision" in n for n in report["analysis_notes"])


def test_the_config_note_comes_before_the_other_notes(project, tmp_path):
    repo(project, a="def f(o):\n    while o.busy:\n        pass\n    return o.ready and o.paid\n")
    write(project / "ruledrift.toml", LAX)

    _, report = check(project, tmp_path / "out", "--base", "HEAD")

    assert len(report["analysis_notes"]) > 1
    assert report["analysis_notes"][0].startswith("ruledrift.toml differs")


def test_the_config_of_the_base_revision_applies(project, tmp_path):
    repo(project, a=RULE)
    write(project / "ruledrift.toml", LAX)
    git(project, "add", "-A")
    git(project, "commit", "-m", "config")
    write(project / "b.py", RULE.replace("check", "verify"))
    (project / "ruledrift.toml").unlink()

    code, report = check(project, tmp_path / "out", "--base", "HEAD")

    assert (code, report["findings"]) == (0, [])
    assert any("ruledrift.toml differs from the base revision" in n for n in report["analysis_notes"])


def test_the_config_change_is_shown_in_the_console(project, tmp_path, capsys):
    repo(project, a=RULE)
    write(project / "ruledrift.toml", LAX)

    check(project, tmp_path / "out", "--base", "HEAD")

    assert "ruledrift.toml differs from the base revision" in capsys.readouterr().out


def test_an_unchanged_config_is_not_mentioned(project, tmp_path, capsys):
    repo(project, a=RULE)
    write(project / "ruledrift.toml", 'fail_on = "HIGH"\n')
    git(project, "add", "-A")
    git(project, "commit", "-m", "config")

    check(project, tmp_path / "out", "--base", "HEAD")

    assert "differs from the base revision" not in capsys.readouterr().out


def test_an_explicit_config_is_used_as_given(project, tmp_path):
    repo(project, a=RULE)
    write(project / "b.py", RULE.replace("check", "verify"))
    write(tmp_path / "ci.toml", LAX)

    code, report = check(project, tmp_path / "out", "--base", "HEAD", "--config", str(tmp_path / "ci.toml"))

    assert (code, report["findings"]) == (0, [])
