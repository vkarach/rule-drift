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
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setattr(providers, "get", lambda spec, keys=None: lambda system, prompt: _answer(SHARED))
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


def test_settings_file_gives_provider_key_and_apply(tmp_path, monkeypatch, capsys):
    project = tmp_path / "p"
    project.mkdir()
    (project / "loans.py").write_text((EXAMPLE / "loans.py").read_text())
    mine = tmp_path / "fix.toml"
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(mine))
    assert cli.main(["config"]) == 0 and "provider = \"claude-cli\"" in mine.read_text()
    assert oct(mine.stat().st_mode & 0o777) == "0o600"
    mine.write_text('provider = "deepseek"\napply = true\n[keys]\ndeepseek = "sk-test"\n')
    seen = {}

    def fake(spec, keys=None):
        seen.update(spec=spec, keys=keys)
        return lambda system, prompt: _answer(SHARED)
    monkeypatch.setattr(providers, "get", fake)
    monkeypatch.chdir(project)
    assert cli.main(["fix", "loans.py"]) == 0
    assert seen == {"spec": "deepseek", "keys": {"deepseek": "sk-test"}}
    assert (project / "loans.py").read_text() == SHARED
    assert "sk-test" not in capsys.readouterr().out


def test_no_provider_anywhere_says_how_to_set_one(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "none.toml"))
    assert cli.main(["fix", str(EXAMPLE)]) == 2
    assert "ruledrift config" in capsys.readouterr().err


def test_saved_key_is_used_when_the_environment_has_none(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert callable(providers.get("deepseek", {"deepseek": "sk-test"}))


def test_config_switches_provider_with_one_command(tmp_path, monkeypatch):
    mine = tmp_path / "fix.toml"
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(mine))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    cli.main(["config", "gemini-cli"])
    assert cli.main(["config", "deepseek:deepseek-reasoner"]) == 1  # chosen, but no key yet
    from ruledrift.fix import settings
    assert settings.load().provider == "deepseek:deepseek-reasoner"
    assert oct(mine.stat().st_mode & 0o777) == "0o600"
    assert cli.main(["config", "chatgpt-web"]) == 2
    assert settings.load().provider == "deepseek:deepseek-reasoner"


def test_saved_values_survive_a_rewrite(tmp_path, monkeypatch):
    from ruledrift.fix import settings
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "fix.toml"))
    want = settings.Settings("openai:gpt-4.1", 5, True, 'pytest -q "a b"', {"openai": 'sk-"x'})
    settings.save(want)
    assert settings.load() == want


def test_menu_status_marks_what_is_connected(tmp_path, monkeypatch):
    from ruledrift.fix import setup
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "fix.toml"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    assert setup.status("openai", {}) == (False, "no key")
    assert setup.status("openai", {"openai": "sk-x"}) == (True, "key saved")
    assert setup.status("deepseek", {}) == (True, "key in DEEPSEEK_API_KEY")
    monkeypatch.setattr(setup.shutil, "which", lambda tool: None)
    assert setup.status("gemini-cli", {}) == (False, "not installed")


def test_choosing_an_api_without_a_key_lists_the_steps(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "fix.toml"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert cli.main(["config", "openai"]) == 1
    out = capsys.readouterr().out
    assert "OpenAI is not connected" in out and "platform.openai.com/api-keys" in out and "3. paste" in out


def test_settings_change_with_one_command(tmp_path, monkeypatch, capsys):
    from ruledrift.fix import settings
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "fix.toml"))
    assert cli.main(["config", "tries", "5"]) == 0 and settings.load().tries == 5
    assert cli.main(["config", "apply", "yes"]) == 0 and settings.load().apply is True
    assert cli.main(["config", "test", "pytest -q"]) == 0 and settings.load().test == "pytest -q"
    assert cli.main(["config", "test"]) == 0 and settings.load().test is None
    assert cli.main(["config", "tries", "99"]) == 2 and settings.load().tries == 5
    capsys.readouterr()
    assert cli.main(["config", "tries"]) == 0 and "tries = 5" in capsys.readouterr().out
