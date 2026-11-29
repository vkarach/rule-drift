import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from ruledrift import changes, cli, repro, source

RULE = "def f(o):\n    return o.ready and not o.hold\n"


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


def git(folder, *args, data=None):
    run = subprocess.run(["git", *args], cwd=folder, input=data, check=True, capture_output=True)
    return run.stdout.decode().strip()


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
@pytest.mark.parametrize("module", ["ruledrift", "ruledrift.cli"])
def test_module_can_be_run_as_a_program(monkeypatch, capsys, module):
    monkeypatch.setattr(sys, "argv", ["ruledrift", "--help"])

    with pytest.raises(SystemExit) as stop:
        runpy.run_module(module, run_name="__main__")

    assert stop.value.code == 0
    assert "compare" in capsys.readouterr().out


def test_compare_can_verify_both_sides(tmp_path, capsys):
    for name in ("left", "right"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "app.py").write_text(RULE, encoding="utf-8")

    code = cli.main(
        ["compare", str(tmp_path / "left"), str(tmp_path / "right"), "--out", str(tmp_path / "out"), "--verify-repro"]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "reproducible: left report.json sha256 " in out
    assert "reproducible: right report.json sha256 " in out


def test_stream_that_cannot_be_reconfigured_is_left_alone():
    stream = object()

    assert cli._write_utf8(stream) is None


def test_second_run_without_a_report_is_an_error(tmp_path):
    with pytest.raises(RuntimeError, match="second run failed: .*path does not exist"):
        repro.verify(b"", [str(tmp_path / "gone"), "--no-cache"])


def test_folder_that_cannot_be_probed_for_a_venv_is_still_walked(tmp_path, monkeypatch):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "app.py").write_text(RULE, encoding="utf-8")
    is_file = Path.is_file

    def denied(self, *args, **kwargs):
        if self.name == source.VENV_MARKER:
            raise PermissionError("denied")
        return is_file(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", denied)

    assert [name for name, _ in source.discover(tmp_path, (), ())] == ["sub/app.py"]


def test_unlistable_root_is_raised_without_an_error_handler(tmp_path):
    with pytest.raises(FileNotFoundError):
        source.discover(tmp_path / "gone", (), ())


def test_symlink_in_a_commit_is_not_read_as_a_file(tmp_path):
    git(tmp_path, "init", "-q")
    blob = git(tmp_path, "hash-object", "-w", "--stdin", data=b"app.py")
    git(tmp_path, "update-index", "--add", "--cacheinfo", f"100644,{blob},app.py")
    git(tmp_path, "update-index", "--add", "--cacheinfo", f"120000,{blob},link.py")
    tree = git(tmp_path, "write-tree")

    assert changes.files_at(tmp_path, tree, sorted) == [("app.py", b"app.py")]


def test_failed_git_command_is_an_error(tmp_path):
    git(tmp_path, "init", "-q")

    with pytest.raises(RuntimeError, match="git ls-tree failed"):
        changes.files_at(tmp_path, "0" * 40, sorted)


def test_failed_content_read_is_an_error(tmp_path):
    with pytest.raises(RuntimeError, match="git cat-file failed"):
        list(changes._contents(tmp_path, ["0" * 40]))


def test_quoted_file_name_in_a_diff_is_refused():
    with pytest.raises(RuntimeError, match="unsupported file name"):
        changes._parse('diff --git a/x b/x\n+++ "b/x\\n"\n')


def test_hunk_without_a_file_is_ignored():
    assert changes._parse("diff --git a/x b/x\n@@ -1 +1 @@\n") == {}


def test_version_flag_prints_the_installed_version(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--version"])
    assert stop.value.code == 0 and capsys.readouterr().out.strip() == f"ruledrift {cli.__version__}"
