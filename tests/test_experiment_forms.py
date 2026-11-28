from types import SimpleNamespace

import pytest

from ruledrift.experiment import run, sandbox, spec

SPEC = """attribute = "label"
test_command = "python check.py"
[target]
file = "{file}"
symbol = "portal"
[probes]
portal = "python probe.py"
"""


@pytest.mark.parametrize(
    "file, content, error",
    [
        ("gone.py", None, "target file not found or not supported: gone.py"),
        ("rules.txt", b"text", "target file not found or not supported: rules.txt"),
        ("rules.py", b"# caf\xe9\ndef portal(o):\n    return o.ready and o.open\n", "file is not UTF-8: rules.py"),
    ],
)
def test_target_that_cannot_be_used_stops_the_experiment(tmp_path, file, content, error):
    (tmp_path / "experiment.toml").write_text(SPEC.format(file=file), encoding="utf-8")
    if content is not None:
        (tmp_path / file).write_bytes(content)

    assert run.run_experiment(tmp_path, []).error == error


def test_failed_project_copy_is_reported_without_the_temporary_path(tmp_path, monkeypatch):
    def denied(folder):
        raise PermissionError(f"denied: {folder}")

    (tmp_path / "experiment.toml").write_text(SPEC.format(file="rules.py"), encoding="utf-8")
    monkeypatch.setattr(run, "temporary_copy", denied)

    assert run.run_experiment(tmp_path, []).error == "could not prepare the temporary copy of the project"


@pytest.mark.parametrize("key", ["target", "probes"])
def test_setting_that_must_be_a_table_is_rejected(tmp_path, key):
    other = "probes" if key == "target" else "target"
    (tmp_path / "experiment.toml").write_text(f"{key} = 1\n[{other}]\n", encoding="utf-8")

    with pytest.raises(ValueError, match=f"{key} must be a table"):
        spec.load(tmp_path)


@pytest.mark.parametrize(
    "system, expected",
    [("posix", [("killpg", 42, 9)]), ("nt", [("taskkill.exe", "/F", "/T", "/PID", "42")])],
)
def test_timed_out_process_is_killed_with_its_children(monkeypatch, system, expected):
    calls = []
    fake_os = SimpleNamespace(
        name=system,
        environ={"SYSTEMROOT": "windows"},
        killpg=lambda pid, sig: calls.append(("killpg", pid, sig)),
    )
    fake_run = lambda argv, **kwargs: calls.append((argv[0].name, *argv[1:]))
    monkeypatch.setattr(sandbox, "os", fake_os)
    monkeypatch.setattr(sandbox, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(sandbox, "subprocess", SimpleNamespace(run=fake_run))
    waited = []

    sandbox._kill_tree(SimpleNamespace(pid=42, wait=lambda: waited.append(True)))

    assert (calls, waited) == (expected, [True])
