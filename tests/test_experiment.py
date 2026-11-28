import sys
from pathlib import Path

from ruledrift import pipeline
from ruledrift.config import Config
from ruledrift.experiment.run import run_experiment
from ruledrift.model import PathResult, Report
from ruledrift.report.json_report import from_json, to_json

PYTHON = Path(sys.executable).as_posix()
SHARED = """def can_dispatch(o):
    return o.ready and not o.hold


def portal(order):
    return can_dispatch(order)


def api(req):
    return can_dispatch(req)


def batch(job):
    return can_dispatch(job)
"""
COPIED = """def portal(order):
    return order.ready and not order.hold


def api(req):
    return req.ready and not req.hold


def batch(job):
    return job.ready and not job.hold
"""
# a probe passes when the new requirement holds: an order without a label is rejected
PROBE = """import sys
from types import SimpleNamespace

import dispatch

order = SimpleNamespace(ready=True, hold=False, label=False)
sys.exit(1 if getattr(dispatch, sys.argv[1])(order) else 0)
"""
TESTS = """from types import SimpleNamespace

import dispatch

order = SimpleNamespace(ready=True, hold=False, label=True)
assert all(check(order) for check in (dispatch.portal, dispatch.api, dispatch.batch))
"""


def probe(name: str) -> str:
    return f'"{PYTHON}" probe.py {name}'


def make(folder: Path, source: str, target: str, *, tests: str = TESTS, probes: dict | None = None, timeout=30):
    probes = probes or {name: probe(name) for name in ("portal", "api", "batch")}
    (folder / "dispatch.py").write_bytes(source.encode())
    (folder / "probe.py").write_text(PROBE, encoding="utf-8")
    (folder / "check.py").write_text(tests, encoding="utf-8")
    lines = [
        'attribute = "label"',
        f"test_command = '\"{PYTHON}\" check.py'",
        f"timeout = {timeout}",
        "[target]",
        'file = "dispatch.py"',
        f'symbol = "{target}"',
        "[probes]",
        *(f"{name} = '{command}'" for name, command in probes.items()),
    ]
    (folder / "experiment.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


def experiment(folder: Path):
    return run_experiment(folder, pipeline.run(folder, Config()).findings)


def outcomes(result) -> list[tuple[str, str, str]]:
    return [(path.name, path.after_one_edit, path.after_all_edits) for path in result.paths]


def test_e1_shared_rule_needs_one_edit(tmp_path):
    result = experiment(make(tmp_path, SHARED, "can_dispatch"))

    assert (result.error, result.target, result.attribute) == ("", "dispatch.py:can_dispatch", "label")
    assert result.edits_required == 1
    assert outcomes(result) == [(name, "PASS", "PASS") for name in ("portal", "api", "batch")]
    assert result.tests_after == "PASS"
    assert result.diff_one == result.diff_all


def test_e2_one_edit_misses_the_other_copies(tmp_path):
    result = experiment(make(tmp_path, COPIED, "portal"))

    assert (result.error, result.edits_required) == ("", 3)
    assert outcomes(result) == [("portal", "PASS", "PASS"), ("api", "FAIL", "PASS"), ("batch", "FAIL", "PASS")]
    assert result.tests_after == "PASS"
    assert result.diff_one.count("+    return (") == 1
    assert result.diff_all.count("+    return (") == 3
    assert (tmp_path / "dispatch.py").read_bytes() == COPIED.encode()


def test_e3_probe_over_the_timeout_is_an_error_not_a_result(tmp_path):
    (tmp_path / "slow.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    probes = {"portal": probe("portal"), "slow": f'"{PYTHON}" slow.py'}
    result = experiment(make(tmp_path, COPIED, "portal", probes=probes, timeout=3))

    assert result.paths == (
        PathResult("portal", "PASS", "PASS"),
        PathResult("slow", "error", "error", "before the change: timed out after 3s"),
    )


def test_probe_that_already_passes_proves_nothing(tmp_path):
    (tmp_path / "ok.py").write_text("", encoding="utf-8")
    result = experiment(make(tmp_path, COPIED, "portal", probes={"ok": f'"{PYTHON}" ok.py'}))

    assert result.paths == (PathResult("ok", "error", "error", "before the change: passed"),)


def test_failing_existing_tests_stop_the_experiment(tmp_path):
    result = experiment(make(tmp_path, COPIED, "portal", tests="raise SystemExit(1)\n"))

    assert result.error == "existing tests did not pass twice before the change: FAIL"
    assert (result.paths, result.diff_one) == ((), "")


def test_existing_tests_broken_by_the_change_are_a_result(tmp_path):
    unlabelled = TESTS.replace("label=True", "label=False")
    result = experiment(make(tmp_path, COPIED, "portal", tests=unlabelled))

    assert (result.error, result.tests_after) == ("", "FAIL")


def test_unknown_target_is_reported(tmp_path):
    result = experiment(make(tmp_path, COPIED, "missing"))

    assert result.error == "no condition found in dispatch.py:missing"


def test_patch_that_breaks_the_syntax_is_not_run(tmp_path):
    folder = make(tmp_path, COPIED, "portal")
    spec = folder / "experiment.toml"
    spec.write_text(spec.read_text(encoding="utf-8").replace('"label"', '"2nd"', 1), encoding="utf-8")
    result = experiment(folder)

    assert result.error == "the patched dispatch.py does not parse"
    assert result.paths == ()


def test_two_conditions_in_the_target_are_ambiguous(tmp_path):
    source = "def portal(o):\n    if o.ready and not o.hold:\n        return True\n    return o.paid and o.open\n"
    result = experiment(make(tmp_path, source, "portal"))

    assert result.error == "2 conditions found in dispatch.py:portal, expected 1"


def test_copy_that_cannot_be_patched_is_reported(tmp_path):
    source = "def portal(a, b):\n    return a.ready and not b.hold\n"
    result = experiment(make(tmp_path, source, "portal"))

    assert result.error.startswith("Cannot patch dispatch.py:2: ambiguous candidate objects")
    assert result.paths == ()


def test_project_without_experiment_file_says_it_was_not_run(tmp_path):
    result = run_experiment(tmp_path, [])

    assert result.error == "experiment.toml not found, the experiment was not run"


def test_result_survives_the_json_report(tmp_path):
    result = experiment(make(tmp_path, COPIED, "portal"))
    report = Report("0.1.0", "c", "i", "MEDIUM", experiment=result)

    assert from_json(to_json(report)).experiment == result
