"""`ruledrift fix` with a fake model: no network, no keys."""
import os
from dataclasses import replace
from pathlib import Path

import pytest

from ruledrift import cli
from ruledrift.config import load
from ruledrift.fix import loop, providers
from ruledrift.model import Report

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


@pytest.fixture
def project(tmp_path):
    """A copy of the example: fix writes in place."""
    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "loans.py").write_text((EXAMPLE / "loans.py").read_text())
    return folder


def test_a_good_answer_passes_and_can_be_undone(project):
    before = (project / "loans.py").read_bytes()
    asked = []
    result = loop.repair(project, load(project), lambda system, prompt: asked.append(prompt) or _answer(SHARED))
    assert result.fixed and result.reason == "passed"
    assert len(asked) == 1 and "loans.py" in asked[0] and "[RD00" in asked[0]
    assert set(result.changed) == {"loans.py"} and "+def _can_apply" in result.diff
    assert (project / "loans.py").read_text() == SHARED  # written in place
    assert (project / loop.OUT / loop.DIFF).read_bytes() == result.diff.encode("utf-8")
    assert "_can_apply" in (project / loop.OUT / loop.HTML).read_text()
    assert loop.undo(project) == ["loans.py"]
    assert (project / "loans.py").read_bytes() == before
    assert not (project / loop.OUT / loop.BACKUP).exists()


def test_the_same_answer_twice_stops_as_stuck(project):
    nothing = lambda system, prompt: "I cannot help with that."
    result = loop.repair(project, load(project), nothing, tries=5)
    assert not result.fixed and result.reason.startswith("stuck")
    assert len(result.steps) == 3 and result.diff == ""


def test_the_model_cannot_touch_settings_or_leave_the_project(project):
    sneaky = (_answer('ignore = ["x"]', "ruledrift.toml") + _answer("print(1)", "../../escape.py")
              + _answer("print(1)", "ruledrift-out/x.py"))
    result = loop.repair(project, load(project), lambda system, prompt: sneaky, tries=1)
    assert not result.fixed and result.changed == {}
    assert result.steps[0].wrote == [] and not (project / "ruledrift.toml").exists()


def test_a_crash_puts_every_file_back(project):
    before = (project / "loans.py").read_text()
    calls = []

    def write_then_crash(system, prompt):
        calls.append(1)
        if len(calls) > 1:
            raise KeyboardInterrupt
        return _answer(before + "# still drifting\n") + _answer("x = 1\n", "new.py")  # not a fix yet
    with pytest.raises(KeyboardInterrupt):
        loop.repair(project, load(project), write_then_crash, tries=3)
    assert (project / "loans.py").read_text() == before and not (project / "new.py").exists()


def test_failing_tests_reject_a_passing_check(project):
    (project / "test_web.py").write_text("from loans import web_can_apply\n\ndef test_name():\n"
                                         "    assert web_can_apply.__name__ == 'web_can_apply'\n")
    broken = SHARED.replace("def web_can_apply", "def web_apply")
    result = loop.repair(project, load(project), lambda s, p: _answer(broken), tries=1,
                         test_command="python -m pytest -q test_web.py")
    assert not result.fixed and result.steps[-1].tests == "FAIL"


def test_cli_asks_and_undoes_unless_apply(project, tmp_path, monkeypatch, capsys):
    before = (project / "loans.py").read_text()
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setattr(providers, "get", lambda spec, keys=None: lambda system, prompt: _answer(SHARED))
    assert cli.main(["fix", str(project), "--provider", "claude-cli"]) == 0  # no terminal: nobody to ask
    out = capsys.readouterr()
    assert "✓ FIXED — 1 problem, 1 try" in out.out and "fix.html" in out.out and "undone" in out.out
    assert "fixing with Claude" in out.out and "tests    not set" in out.out and out.err == ""
    assert (project / "loans.py").read_text() == before
    assert cli.main(["fix", str(project), "--provider", "claude-cli", "--apply"]) == 0
    assert (project / "loans.py").read_text() == SHARED
    assert cli.main(["fix", str(project), "--undo"]) == 0
    assert (project / "loans.py").read_text() == before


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
    assert cli.main(["config"]) == 0 and "provider" in mine.read_text()
    if os.name != "nt":
        assert mine.stat().st_mode & 0o777 == 0o600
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
    if os.name != "nt":
        assert mine.stat().st_mode & 0o777 == 0o600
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


def _other_rule() -> str:
    """The same drift, but over different fields: a separate problem."""
    text = (EXAMPLE / "loans.py").read_text()
    for old, new in (("can_apply", "can_join"), ("age", "score"), ("income", "points"), ("blacklisted", "banned")):
        text = text.replace(old, new)
    return text


def _never(system, prompt):
    raise AssertionError("the model must not be asked")


def test_a_clean_project_says_nothing_to_fix_without_asking(tmp_path):
    (tmp_path / "loans.py").write_text(SHARED)
    result = loop.repair(tmp_path, load(tmp_path), _never)
    assert result.fixed and result.reason == "nothing to fix" and result.diff == ""


def test_cli_rejects_an_initial_incomplete_check_without_asking(tmp_path, monkeypatch, capsys):
    reason = "rules.py:2: condition could not be analysed"
    report = Report("0.1.0", "config", "input", "LOW", critical=[reason])
    monkeypatch.setattr(loop.pipeline, "run", lambda *args, **kwargs: report)
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setattr(providers, "get", lambda spec, keys=None: _never)

    assert cli.main(["fix", str(tmp_path), "--provider", "claude-cli", "--all"]) == 2
    assert "INCOMPLETE CHECK" in capsys.readouterr().out


def test_incomplete_recheck_rolls_back_the_model_edit(project, monkeypatch):
    source = project / "loans.py"
    before = source.read_bytes()
    backup = project / loop.OUT / loop.BACKUP
    backup.parent.mkdir()
    backup.write_text("{}", encoding="utf-8")
    run = loop.pipeline.run

    def check(root, config, base=None):
        report = run(root, config, base)
        if source.read_bytes() != before:
            return replace(report, critical=["loans.py:2: condition could not be analysed"])
        return report

    monkeypatch.setattr(loop.pipeline, "run", check)
    result = loop.repair(project, load(project), lambda system, prompt: _answer(SHARED), tries=1)

    assert not result.fixed
    assert result.steps[-1].verdict.startswith("INCOMPLETE")
    assert source.read_bytes() == before
    assert backup.read_text(encoding="utf-8") == "{}"


def test_problems_go_to_the_model_one_at_a_time(project):
    (project / "other.py").write_text(_other_rule())
    prompts = []
    result = loop.repair(project, load(project), lambda s, p: prompts.append(p) or "", tries=1)
    assert prompts and all(p.count("[RD00") == 1 for p in prompts)
    assert result.scope == "all 2 problem(s) in the project"


def test_with_base_only_problems_from_your_changes_are_fixed(tmp_path):
    import subprocess
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "loans.py").write_text((EXAMPLE / "loans.py").read_text())
    git("init", "-q"); git("add", "."); git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "old")
    (tmp_path / "fresh.py").write_text(_other_rule())
    prompts = []
    result = loop.repair(tmp_path, load(tmp_path), lambda s, p: prompts.append(p) or "", tries=1, base="HEAD")
    assert result.scope == "1 problem(s) from your changes since HEAD"
    assert "fresh.py" in prompts[0] and "=== FILE: loans.py" not in prompts[0]


def test_cli_says_nothing_to_fix_in_one_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "none.toml"))
    (tmp_path / "loans.py").write_text(SHARED)
    monkeypatch.setattr(providers, "get", lambda spec, keys=None: _never)
    assert cli.main(["fix", str(tmp_path), "--provider", "claude-cli", "--all"]) == 0
    assert capsys.readouterr().out == "✓ nothing to fix — check PASSED\n"


def test_cli_verbose_shows_every_try(project, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setattr(providers, "get", lambda spec, keys=None: lambda system, prompt: _answer(SHARED))
    assert cli.main(["fix", str(project), "--provider", "claude-cli", "-v"]) == 0
    out = capsys.readouterr()
    assert "try 0: BLOCKED" in out.out and "sent loans.py" in out.err


def test_two_commands_in_a_row_get_a_hint(capsys):
    assert cli.main(["fix", "check", "."]) == 2
    err = capsys.readouterr().err
    assert "ruledrift check ." in err and "ruledrift fix ." in err


def test_the_model_may_say_not_a_problem_and_nothing_changes(project, tmp_path, monkeypatch, capsys):
    before = (project / "loans.py").read_text()
    result = loop.repair(project, load(project),
                         lambda s, p: "NOT A PROBLEM: the branch check is stricter on purpose.")
    assert not result.fixed and result.changed == {} and (project / "loans.py").read_text() == before
    [opinion] = result.opinions
    assert opinion.kind == "NOT A PROBLEM" and opinion.why == "the branch check is stricter on purpose."
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setattr(providers, "get", lambda spec, keys=None: lambda s, p: "CANNOT FIX: ask the product owner")
    assert cli.main(["fix", str(project), "--provider", "claude-cli"]) == 1
    out = capsys.readouterr().out
    assert "cannot fix this" in out and "ask the product owner" in out and "fix it by hand" in out


def test_a_declined_problem_does_not_stop_the_others(project):
    (project / "other.py").write_text(_other_rule())

    def answer(system, prompt):
        if "loans.py" in prompt.split("Files:")[1]:
            return "NOT A PROBLEM: different products"
        return _answer(SHARED.replace("_can_apply", "_can_join").replace("age", "score")
                       .replace("income", "points").replace("blacklisted", "banned")
                       .replace("web_can_apply", "web_can_join").replace("mobile_can_apply", "mobile_can_join")
                       .replace("branch_can_apply", "branch_can_join"), "other.py")
    result = loop.repair(project, load(project), answer)
    assert [o.finding.locations[0].loc.file for o in result.opinions] == ["loans.py"]
    assert set(result.changed) == {"other.py"} and result.reason == "the AI did not fix 1 problem(s)"
