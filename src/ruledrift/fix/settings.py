"""Personal settings for `ruledrift fix`, outside every project (keys must never land in git).

~/.config/ruledrift/fix.toml, or $RULEDRIFT_FIX_CONFIG.
"""
import os
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

TEMPLATE = '''# ruledrift fix: your own settings, not part of any project
# provider: claude-cli, gemini-cli, codex-cli (your login, no key)
#           anthropic, openai, gemini, deepseek (API key below or in the environment)
# a model can be named after a colon: "deepseek:deepseek-reasoner"
# provider = "claude-cli"   (or run `ruledrift config` to choose from a menu)
tries = 3          # model answers at most
apply = false      # true: write a passing fix into the project without asking for --apply
# test = "pytest -q"   # default: test_command from experiment.toml

[keys]             # only for API providers; an environment variable wins
# deepseek = "sk-..."
# openai = "sk-..."
# gemini = "..."
# anthropic = "sk-ant-..."
'''


@dataclass(frozen=True)
class Settings:
    provider: str | None = None
    tries: int = 3
    apply: bool = False
    test: str | None = None
    keys: dict[str, str] = field(default_factory=dict)


def path() -> Path:
    if custom := os.environ.get("RULEDRIFT_FIX_CONFIG"):
        return Path(custom)
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "ruledrift" / "fix.toml"


def create() -> Path:
    """Write the template once, readable only by you."""
    file = path()
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(TEMPLATE, encoding="utf-8")
        file.chmod(0o600)
    return file


def save(mine: Settings) -> Path:
    """Rewrite the file from values; comments stay in TEMPLATE for `ruledrift config edit`."""
    def q(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    lines = ["# ruledrift fix settings; change with `ruledrift config`", f"provider = {q(mine.provider or '')}",
             f"tries = {mine.tries}", f"apply = {'true' if mine.apply else 'false'}"]
    lines += [f"test = {q(mine.test)}"] if mine.test else []
    lines += ["", "[keys]"] + [f"{name} = {q(key)}" for name, key in sorted(mine.keys.items())]
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.touch(mode=0o600, exist_ok=True)
    file.chmod(0o600)
    file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return file


def load() -> Settings:
    file = path()
    if not file.is_file():
        return Settings()
    data = tomllib.loads(file.read_text(encoding="utf-8"))
    unknown = sorted(set(data) - {"provider", "tries", "apply", "test", "keys"})
    if unknown:
        raise ValueError(f"{file}: unknown settings: {', '.join(unknown)}")
    keys = data.get("keys", {})
    if keys and os.name == "posix" and file.stat().st_mode & (stat.S_IRGRP | stat.S_IROTH):
        print(f"ruledrift: warning: {file} holds keys and others can read it; run chmod 600 on it", file=sys.stderr)
    tries = data.get("tries", 3)
    if not isinstance(tries, int) or isinstance(tries, bool) or tries < 1:
        raise ValueError(f"{file}: tries must be a positive integer, got {tries!r}")
    return Settings(data.get("provider"), tries, bool(data.get("apply", False)), data.get("test"),
                    {str(k): str(v) for k, v in keys.items()})
