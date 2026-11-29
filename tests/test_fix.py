"""`ruledrift fix` with a fake model: no network, no keys."""
from pathlib import Path

import pytest

from ruledrift import cli
from ruledrift.config import load
from ruledrift.fix import loop, providers

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "boundary_drift"
SHARED = '''"""One copy of the age check lost its boundary: `>= 18` became `> 18`."""


def _can_apply(applicant):
    return applicant.age >= 18 and applicant.income > 0 and not applicant.blacklisted


def web_can_apply(applicant):
    return _can_apply(applicant)


def mobile_can_apply(applicant):
    return _can_apply(applicant)


def branch_can_apply(applicant):
    return _can_apply(applicant)
'''


def _answer(text: str, name: str = "loans.py") -> str:
    return f"=== FILE: {name} ===\n{text}\n=== END ==="


def test_a_good_answer_passes_and_the_project_is_untouched():
    before = (EXAMPLE / "loans.py").read_text()
    asked = []
    result = loop.repair(EXAMPLE, load(EXAMPLE), lambda system, prompt: asked.append(prompt) or _answer(SHARED))
    assert result.fixed and result.reason == "passed"
    assert len(asked) == 1 and "loans.py" in asked[0] and "[RD00" in asked[0]
    assert set(result.changed) == {"loans.py"} and "+def _can_apply" in result.diff
    assert (EXAMPLE / "loans.py").read_text() == before  # only the scratch copy changed


def test_the_same_answer_twice_stops_as_stuck():
    nothing = lambda system, prompt: "I cannot help with that."
    result = loop.repair(EXAMPLE, load(EXAMPLE), nothing, tries=5)
    assert not result.fixed and result.reason.startswith("stuck")
    assert len(result.steps) == 3 and result.diff == ""


def test_the_model_cannot_touch_settings_or_leave_the_copy():
    sneaky = _answer('ignore = ["x"]', "ruledrift.toml") + _answer("print(1)", "../../escape.py")
    result = loop.repair(EXAMPLE, load(EXAMPLE), lambda system, prompt: sneaky, tries=1)
    assert not result.fixed and result.changed == {}
    assert result.steps[0].wrote == []


def test_failing_tests_reject_a_passing_check(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "loans.py").write_text((EXAMPLE / "loans.py").read_text())
    (project / "test_web.py").write_text("from loans import web_can_apply\n\ndef test_name():\n"
                                         "    assert web_can_apply.__name__ == 'web_can_apply'\n")
    broken = SHARED.replace("def web_can_apply", "def web_apply")
    result = loop.repair(project, load(project), lambda s, p: _answer(broken), tries=1,
                         test_command="python -m pytest -q test_web.py")
    assert not result.fixed and result.steps[-1].tests == "FAIL"


def test_cli_prints_the_diff_and_writes_only_with_apply(tmp_path, monkeypatch, capsys):
    project = tmp_path / "p"
    project.mkdir()
    (project / "loans.py").write_text((EXAMPLE / "loans.py").read_text())
    monkeypatch.setattr(providers, "get", lambda spec: lambda system, prompt: _answer(SHARED))
    assert cli.main(["fix", str(project), "--provider", "claude-cli"]) == 0
    out = capsys.readouterr()
    assert "✓ FIXED" in out.out and "--apply" in out.out and "sending to claude-cli: loans.py" in out.err
    assert "def _can_apply" not in (project / "loans.py").read_text()
    assert cli.main(["fix", str(project), "--provider", "claude-cli", "--apply"]) == 0
    assert (project / "loans.py").read_text() == SHARED


def test_unknown_provider_and_missing_key(monkeypatch):
    with pytest.raises(ValueError, match="unknown provider"):
        providers.get("chatgpt-web")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        providers.get("deepseek")
