import json

import pytest

from ruledrift import cli

PROJECT = {
    "a.py": "def f(o):\n    return o.paid and not o.hold\n",
    "check.py": "import os, sys\nsys.exit(0 if os.getenv('RULEDRIFT_TOKEN') else 1)\n",
    "experiment.toml": (
        'attribute = "label"\ntest_command = "python check.py"\n'
        '[target]\nfile = "a.py"\nsymbol = "f"\n[probes]\ndirect = "python check.py"\n'
    ),
}


@pytest.mark.parametrize("options, token_seen", [
    ([], False),
    (["--experiment-env", "RULEDRIFT_TOKEN"], True),
    (["--experiment-env", "RULEDRIFT_TOKEN", "--verify-repro"], True),
])
def test_project_code_sees_only_the_variables_named_on_the_command_line(tmp_path, monkeypatch, options, token_seen):
    monkeypatch.setenv("RULEDRIFT_TOKEN", "secret")
    project = tmp_path / "project"
    project.mkdir()
    for name, text in PROJECT.items():
        (project / name).write_text(text, encoding="utf-8")

    code = cli.main(["check", str(project), "--experiment", "--no-cache", "--out", str(tmp_path / "out"), *options])
    experiment = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))["experiment"]

    assert code == 0
    assert experiment["error"] == ("" if token_seen else "existing tests did not pass twice before the change: FAIL")
