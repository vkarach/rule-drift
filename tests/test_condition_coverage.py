import json

import pytest
from test_changes import isolated_git, repo, write  # noqa: F401

from ruledrift.adapters.python import extract
from ruledrift.cli import main
from ruledrift.experiment.run import _target
from ruledrift.experiment.spec import Spec
from ruledrift.normalize import normalize
from ruledrift.parsing import parse


def fragments(body, params="o"):
    source = (f"def rule({params}):\n" + "\n".join("    " + line for line in body.splitlines())).encode()
    return extract("rules.py", parse("python", source), source)


@pytest.mark.parametrize("body", [
    "if o.ready and not o.hold: send(o)",
    "allowed = o.ready and not o.hold\nif allowed: send(o)",
    "if not o.ready or o.hold:\n    logger.warning('blocked')\n    return False",
    "return [x for x in o.orders if x.ready if not x.hold]",
    'return {"eligible": o.ready and not o.hold}',
    "return False if not o.ready or o.hold else True",
    "allowed = o.ready and not o.hold\nreturn allowed",
    'allowed = o.ready and not o.hold\nreturn {"ok": allowed}',
    "if not o.ready or o.hold:\n    pass\nelse:\n    send(o)",
    "if o.ready:\n    return not o.hold\nreturn False",
])
def test_forms_reach_the_same_rule(body):
    [actual] = fragments(body)
    [expected] = fragments("return o.ready and not o.hold")
    assert normalize(actual) == normalize(expected)


def test_fallthrough_return_requires_passing_the_guard():
    _, returned = fragments("if not o.enabled: return False\nreturn o.a and o.b")
    [expected] = fragments("return o.enabled and o.a and o.b")
    assert normalize(returned) == normalize(expected)


def test_elif_action_includes_prior_condition():
    first, second = fragments("if o.enabled: send(o)\nelif o.ready: queue(o)")
    [expected] = fragments("return not o.enabled and o.ready")
    assert normalize(second) == normalize(expected)
    assert [first.decision, second.decision] == ["call send", "call queue"]


def test_new_forms_cache_hash_seeds_and_creation_order(tmp_path):
    files = {
        "portal": "def f(o):\n    if o.ready and o.days > 30: send(o)",
        "api": 'def f(req):\n    return {"ok": req.ready and req.days >= 30}',
        "batch": "def f(orders):\n    return [o for o in orders if o.ready and o.days >= 30]",
        "unknown": "def f(o):\n    if o.ready: result = o.days\n    return result",
    }
    out = tmp_path / "out"
    reports = []
    for index, order in enumerate((files, reversed(files))):
        folder = tmp_path / str(index)
        for key in order:
            write(folder / (key + ".py"), files[key])
        for flags in ([], [], ["--verify-repro"]):
            assert main(["check", str(folder), "--out", str(out), *flags]) == 1
            reports.append((out / "report.json").read_bytes())
    assert len(set(reports)) == 1
    result = json.loads(reports[0])
    [finding] = result["findings"]
    assert finding["rule"] == "RD002"
    assert {f["loc"]["file"] for f in finding["locations"]} == {"portal.py", "api.py", "batch.py"}
    assert any("30" in d and "witness" in d for d in finding["difference"])
    assert result["coverage"] == {"files_read": 4, "extracted": 4, "eligible": 3}  # `return result` is no condition
    assert any("unresolved return value" in s for s in result["analysis_notes"])
    sarif = json.loads((out / "report.sarif").read_bytes())["runs"][0]
    assert sarif["properties"]["coverage"] == result["coverage"]
    assert sarif["invocations"][0]["toolExecutionNotifications"]


def test_history_recovers_divergence_and_moved_lines(tmp_path):
    old = "def allow(o):\n    if o.ready and not o.hold: send(o)\n"
    project = repo(tmp_path, portal=old, api=old, batch=old)
    write(project / "portal.py", "\n\n" + old.replace("not o.hold", "(not o.hold or o.priority)"))
    out = tmp_path / "out"
    assert main(["check", str(project), "--base", "HEAD", "--no-cache", "--out", str(out)]) == 1
    [finding] = json.loads((out / "report.json").read_bytes())["findings"]
    assert (finding["rule"], finding["introduced_by_patch"], finding["edits_required"]) == ("RD002", True, 3)
    assert any("base revision" in d for d in finding["difference"])
    assert any("witness" in d for d in finding["difference"])


def test_independent_actions_do_not_imply_drift(tmp_path):
    write(tmp_path / "tasks.py", "def portal(o):\n    if o.ready and o.days > 30: send(o)\n"
          "def reminders(o):\n    if o.ready and o.days >= 30: remind(o)\n")
    assert main(["check", str(tmp_path), "--no-cache", "--out", str(tmp_path / "out")]) == 0


def test_experiment_selects_the_specified_editable_line(tmp_path):
    write(tmp_path / "tasks.py", "def f(o):\n    if o.ready: send(o)\n    if o.hold: log(o)")
    spec = Spec("tasks.py", "f", "label", "", (), 2, line=3)
    assert _target(tmp_path, spec).text == "o.hold"


def test_nested_comprehension_reports_the_limit_in_a_warm_cache(tmp_path, capsys):
    write(tmp_path / "tasks.py", "def f(xs):\n    return [y for x in xs for y in x if y.a and y.b]")
    out = tmp_path / "out"
    for _ in range(2):
        assert main(["check", str(tmp_path), "--out", str(out)]) == 0
        assert "no eligible conditions to compare" in capsys.readouterr().out
        data = json.loads((out / "report.json").read_bytes())
        assert data["analysis_notes"] == ["tasks.py:2: nested comprehension"]
        assert data["coverage"]["extracted"] == 0


def test_ambiguous_multiple_edits_are_not_assigned_to_former_copies(tmp_path):
    before = "def f(o):\n    if o.ready and not o.hold: send(o)\n    if o.a and o.b: send(o)\n"
    project = repo(tmp_path, portal=before, api=before)
    after = before.replace("not o.hold", "(not o.hold or o.priority)").replace("o.b:", "(o.b or o.c):")
    write(project / "portal.py", after)
    out = tmp_path / "out"
    assert main(["check", str(project), "--base", "HEAD", "--no-cache", "--out", str(out)]) == 0
    assert not json.loads((out / "report.json").read_bytes())["findings"]
