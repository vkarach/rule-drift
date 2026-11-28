import hashlib
from pathlib import Path

from fixtures.fragments import PATCH_B

from ruledrift import detect
from ruledrift.cli import main
from ruledrift.model import Finding

PROJECT = Path(__file__).parent.parent / "examples" / "patch_b"


def verify(out: Path, *extra: str) -> int:
    return main(["check", str(PROJECT), "--out", str(out), "--verify-repro", *extra])


def test_prints_the_hash_of_the_report(tmp_path, capsys):
    assert verify(tmp_path) == 1  # Patch B triggers RD001 at the default MEDIUM threshold.
    digest = hashlib.sha256((tmp_path / "report.json").read_bytes()).hexdigest()
    assert f"reproducible: report.json sha256 {digest}" in capsys.readouterr().out


def test_second_run_uses_the_same_config(tmp_path):
    config = tmp_path / "custom.toml"
    config.write_text("min_terms = 3\n", encoding="utf-8")
    assert verify(tmp_path / "out", "--config", str(config)) == 0


def test_different_reports_are_a_tool_error(tmp_path, monkeypatch, capsys):
    only_here = Finding(id="x", rule="RD001", risk="MEDIUM", locations=tuple(PATCH_B))
    monkeypatch.setattr(detect, "detect", lambda fragments, min_terms, **_: [only_here])
    assert verify(tmp_path) == 2
    captured = capsys.readouterr()
    assert "differ" in captured.err
    assert "reproducible" not in captured.out
