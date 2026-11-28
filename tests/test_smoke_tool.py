import io
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


def load_smoke():
    spec = spec_from_file_location("smoke", Path(__file__).resolve().parents[1] / "tools" / "smoke.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smoke_runs_on_a_console_that_is_not_utf8(monkeypatch):
    smoke = load_smoke()

    def missing_path(tmp):
        smoke.write(tmp / "unreadable" / "b.py", "")
        return [("missing", ["check", str(tmp / "nope")], 2, "NOT CHECKED — path does not exist")]

    monkeypatch.setattr(smoke, "examples", lambda: [])
    monkeypatch.setattr(smoke, "odd_inputs", missing_path)
    console = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(console, encoding="cp1251"))

    code = smoke.main()
    sys.stdout.flush()

    assert (code, "1 of 1 as expected" in console.getvalue().decode("utf-8")) == (0, True)
