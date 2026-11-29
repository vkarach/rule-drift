"""The same input gives the same output, byte for byte, whatever the process, folder or file order.

The verdict is used as a merge gate, so a rerun must never change it: these tests vary everything
that is not the input (hash seed, absolute path, order of files on disk, the cache, earlier runs in
the same process) and compare every output format.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ruledrift import pipeline
from ruledrift.cli import main
from ruledrift.config import Config
from ruledrift.report.json_report import to_json

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
OUTPUTS = ("report.json", "report.sarif", "stdout")


def _library(name: str) -> Path:
    spec = importlib.util.find_spec(name)
    return Path(next(iter(spec.submodule_search_locations)))


def _run(path: Path, out: Path, seed: str, *extra: str) -> dict[str, bytes]:
    env = {**os.environ, "NO_COLOR": "1", "PYTHONHASHSEED": seed}
    run = subprocess.run([sys.executable, "-m", "ruledrift", "check", str(path), "--out", str(out), *extra],
                         capture_output=True, env=env)
    assert run.returncode in (0, 1), run.stderr.decode(errors="replace")
    return {"report.json": (out / "report.json").read_bytes(), "report.sarif": (out / "report.sarif").read_bytes(),
            "stdout": run.stdout}


def _copy_reversed(source: Path, target: Path) -> Path:
    """The same files in another folder, created in the opposite order."""
    files = sorted(p for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    for path in reversed(files):
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    return target


@pytest.mark.parametrize("target", ["examples", "pathspec"])
def test_hash_seed_does_not_change_any_output(tmp_path, target):
    path = EXAMPLES if target == "examples" else _library("pathspec")
    runs = [_run(path, tmp_path / seed, seed, "--no-cache") for seed in ("0", "1", "4242")]
    for name in OUTPUTS:
        assert runs[0][name] == runs[1][name] == runs[2][name], name


def test_folder_and_file_order_do_not_change_the_report(tmp_path):
    first = _run(EXAMPLES / "telecom_roaming" / "patch_b", tmp_path / "a", "0", "--no-cache")
    moved = _copy_reversed(EXAMPLES / "telecom_roaming" / "patch_b", tmp_path / "elsewhere" / "patch_b")
    second = _run(moved, tmp_path / "b", "1", "--no-cache")
    assert first["report.json"] == second["report.json"]
    assert first["report.sarif"] == second["report.sarif"]


def test_cache_does_not_change_the_report(tmp_path):
    project = _copy_reversed(EXAMPLES, tmp_path / "project")
    fresh = _run(project, tmp_path / "fresh", "0", "--no-cache")
    filled = _run(project, tmp_path / "filled", "1")   # writes the cache
    reused = _run(project, tmp_path / "reused", "2")   # reads it
    assert fresh["report.json"] == filled["report.json"] == reused["report.json"]


def test_agent_output_is_stable(tmp_path):
    outputs = {_run(EXAMPLES / "drift", tmp_path / seed, seed, "--no-cache", "--format", "agent")["stdout"]
               for seed in ("0", "7")}
    assert len(outputs) == 1


def test_renaming_a_local_keeps_finding_ids(tmp_path):
    def ids(text: str) -> list[str]:
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        folder.mkdir()
        (folder / "a.py").write_text(text, encoding="utf-8")
        out = folder / "out"
        main(["check", str(folder), "--out", str(out), "--no-cache"])
        return [f["id"] for f in json.loads((out / "report.json").read_text(encoding="utf-8"))["findings"]]

    rule = "def portal(o):\n    return o.ready and not o.hold\n\n\ndef api(o):\n    return o.ready and not o.hold\n"
    renamed = rule.replace("def api(o):\n    return o.ready and not o.hold",
                           "def api(order):\n    return order.ready and not order.hold")
    assert ids(rule) == ids(renamed) != []


def test_repeated_runs_in_one_process_match_a_fresh_process(tmp_path):
    """Memoized fingerprints and other module state must not leak from one run into the next."""
    path = _library("pathspec")
    in_process = [to_json(pipeline.run(path, Config())) for _ in range(2)]
    pipeline.run(EXAMPLES, Config())  # fill caches with unrelated trees in between
    in_process.append(to_json(pipeline.run(path, Config())))
    fresh = _run(path, tmp_path / "fresh", "3", "--no-cache")["report.json"].decode("utf-8")
    assert in_process[0] == in_process[1] == in_process[2] == fresh
