"""`ruledrift config` and the logged-in CLI providers, with no real tool started."""
import subprocess
from types import SimpleNamespace

import pytest

from ruledrift.fix import providers, settings, setup

FULL = "C:/tools/claude.cmd"


@pytest.fixture
def mine(tmp_path, monkeypatch):
    monkeypatch.setenv("RULEDRIFT_FIX_CONFIG", str(tmp_path / "fix.toml"))
    for env in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    return tmp_path


def _which(*installed):
    return lambda tool: f"C:/tools/{tool}.cmd" if tool in installed else None


def _answers(monkeypatch, *typed):
    queue = list(typed)
    monkeypatch.setattr("builtins.input", lambda prompt="": queue.pop(0))


def _tty(monkeypatch, on=True):
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: on)


# providers.signed_in


def test_claude_sign_in_is_asked_by_full_path(monkeypatch):
    monkeypatch.setattr(providers.shutil, "which", _which("claude"))
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(returncode=0, stdout='{"loggedIn": true}')

    monkeypatch.setattr(providers.subprocess, "run", run)
    assert providers.signed_in("claude-cli") is True
    assert seen == [[FULL, "auth", "status"]]


def test_sign_in_states(monkeypatch, tmp_path):
    monkeypatch.setattr(providers.shutil, "which", _which("claude", "codex", "gemini"))
    monkeypatch.setattr(providers.subprocess, "run", lambda argv, **kw: SimpleNamespace(returncode=1, stdout=""))
    assert providers.signed_in("claude-cli") is False
    assert providers.signed_in("codex-cli") is False

    def broken(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 20)

    monkeypatch.setattr(providers.subprocess, "run", broken)
    assert providers.signed_in("claude-cli") is None

    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert providers.signed_in("gemini-cli") is False
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini" / "oauth_creds.json").write_text("{}", encoding="utf-8")
    assert providers.signed_in("gemini-cli") is True

    monkeypatch.setattr(providers.shutil, "which", _which())
    assert providers.signed_in("codex-cli") is False


# providers._cli


def test_cli_provider_sends_the_prompt_to_the_full_path(monkeypatch):
    monkeypatch.setattr(providers.shutil, "which", _which("claude", "codex"))
    seen = {}

    def run(argv, **kwargs):
        seen["argv"], seen["input"] = argv, kwargs["input"]
        return SimpleNamespace(returncode=0, stdout="patch", stderr="")

    monkeypatch.setattr(providers.subprocess, "run", run)
    assert providers._cli(providers.CLIS["claude-cli"], "opus")("system", "prompt") == "patch"
    assert seen["argv"][:3] == [FULL, "--model", "opus"]
    assert seen["input"] == "system\n\nprompt"
    providers._cli(providers.CLIS["codex-cli"], "gpt-5")("s", "p")
    assert seen["argv"][:3] == ["C:/tools/codex.cmd", "-m", "gpt-5"]


def test_cli_provider_errors(monkeypatch):
    monkeypatch.setattr(providers.shutil, "which", _which())
    with pytest.raises(ValueError, match="not installed"):
        providers._cli(providers.CLIS["claude-cli"], "")
    monkeypatch.setattr(providers.shutil, "which", _which("claude"))
    monkeypatch.setattr(providers.subprocess, "run",
                        lambda argv, **kw: SimpleNamespace(returncode=3, stdout="", stderr="not logged in"))
    with pytest.raises(RuntimeError, match="claude auth login"):
        providers._cli(providers.CLIS["claude-cli"], "")("s", "p")


# setup._menu


def test_menu_picks_a_provider_an_option_or_nothing(mine, monkeypatch, capsys):
    monkeypatch.setattr(setup, "status", lambda name, keys: (name == "deepseek", "x"))
    _answers(monkeypatch, "", "1", str(len(setup.CHOICES) + 3))
    assert setup._menu(settings.Settings()) is None
    assert "First run" in capsys.readouterr().out
    assert setup._menu(settings.Settings(provider="deepseek")) == "claude-cli"
    assert "<- now" in capsys.readouterr().out
    assert setup._menu(settings.Settings()) == "test"


def test_menu_rejects_a_number_out_of_range(mine, monkeypatch):
    monkeypatch.setattr(setup, "status", lambda name, keys: (False, "x"))
    _answers(monkeypatch, "99")
    with pytest.raises(ValueError, match="pick a number"):
        setup._menu(settings.Settings())


# setup.run


def test_run_shows_and_sets_options(mine, capsys):
    assert setup.run(["tries"]) == 0
    assert "tries = 3" in capsys.readouterr().out
    assert setup.run(["tries", "5"]) == 0
    assert settings.load().tries == 5
    with pytest.raises(ValueError, match="apply must be"):
        setup.run(["apply", "maybe"])
    with pytest.raises(ValueError, match="unknown provider"):
        setup.run(["nope"])


def test_run_without_a_terminal_prints_the_current_provider(mine, monkeypatch, capsys):
    _tty(monkeypatch, False)
    assert setup.run([]) == 0
    assert "provider: not set" in capsys.readouterr().out


def test_run_menu_sets_an_option_or_connects_a_provider(mine, monkeypatch):
    _tty(monkeypatch)
    monkeypatch.setattr(setup, "_menu", lambda mine: "tries")
    _answers(monkeypatch, "4")
    assert setup.run([]) == 0
    assert settings.load().tries == 4
    monkeypatch.setattr(setup, "_menu", lambda mine: None)
    assert setup.run([]) == 0
    monkeypatch.setattr(setup, "_menu", lambda mine: "deepseek")
    monkeypatch.setattr(setup, "_connect", lambda name: name == "deepseek")
    assert setup.run([]) == 0
    assert settings.load().provider == "deepseek"


def test_run_edit_opens_the_editor(mine, monkeypatch, capsys):
    monkeypatch.setenv("EDITOR", "myeditor --wait")
    opened = []
    monkeypatch.setattr(setup.subprocess, "run", lambda argv: opened.append(argv))
    assert setup.run(["edit"]) == 0
    assert opened == [["myeditor", "--wait", str(settings.path())]]
    assert "settings:" in capsys.readouterr().out


# setup._connect


def test_connect_a_ready_or_missing_tool(mine, monkeypatch, capsys):
    monkeypatch.setattr(setup, "status", lambda name, keys: (True, "signed in"))
    assert setup._connect("claude-cli") is True
    monkeypatch.setattr(setup, "status", lambda name, keys: (False, "not installed"))
    assert setup._connect("claude-cli") is False
    assert "install it" in capsys.readouterr().out


def test_connect_signs_in_when_asked(mine, monkeypatch, capsys):
    states = [(False, "not signed in"), (True, "signed in")]
    monkeypatch.setattr(setup, "status", lambda name, keys: states.pop(0))
    monkeypatch.setattr(setup.providers, "command", lambda argv: argv)
    logins = []
    monkeypatch.setattr(setup.subprocess, "run", lambda argv: logins.append(argv))
    _tty(monkeypatch)
    _answers(monkeypatch, "")
    assert setup._connect("gemini-cli") is True
    assert logins == [["gemini"]]
    assert "Login with Google" in capsys.readouterr().out


def test_connect_without_sign_in_lists_the_steps(mine, monkeypatch, capsys):
    monkeypatch.setattr(setup, "status", lambda name, keys: (False, "not signed in"))
    _tty(monkeypatch, False)
    assert setup._connect("codex-cli") is False
    assert "codex login" in capsys.readouterr().out


def test_connect_saves_a_pasted_key(mine, monkeypatch):
    monkeypatch.setattr(setup, "status", lambda name, keys: (False, "no key"))
    _tty(monkeypatch)
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: " sk-new ")
    assert setup._connect("openai") is True
    assert settings.load().keys == {"openai": "sk-new"}
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: "")
    assert setup._connect("deepseek") is False
