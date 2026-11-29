"""`ruledrift config`: choose who fixes, see what is connected, connect it."""
import dataclasses
import getpass
import os
import shlex
import shutil
import subprocess
import sys

from ..report.text_report import _paint, use_color
from . import providers, settings

# name, menu label, where a key comes from (API) or how to install the tool (CLI)
CHOICES = [
    ("claude-cli", "Claude    your Claude Code account", "curl -fsSL https://claude.ai/install.sh | bash"),
    ("gemini-cli", "Gemini    your Google account", "npm install -g @google/gemini-cli"),
    ("codex-cli", "GPT       your ChatGPT account", "npm install -g @openai/codex"),
    ("deepseek", "DeepSeek  API key", "https://platform.deepseek.com/api_keys"),
    ("openai", "OpenAI    API key", "https://platform.openai.com/api-keys"),
    ("gemini", "Gemini    API key", "https://aistudio.google.com/apikey"),
    ("anthropic", "Claude    API key", "https://console.anthropic.com/settings/keys"),
]
_HOW = {name: how for name, _, how in CHOICES}
_LABEL = {name: label.split()[0] for name, label, _ in CHOICES}


def green(text: str) -> str:
    return _paint(text, "green", use_color())


def red(text: str) -> str:
    return _paint(text, "red", use_color())


def key_env(name: str) -> str | None:
    return providers.ANTHROPIC.key_env if name == "anthropic" else getattr(providers.APIS.get(name), "key_env", None)


def status(name: str, keys: dict[str, str]) -> tuple[bool, str]:
    """(connected, short text) for the menu."""
    if name in providers.CLIS:
        tool = providers.CLIS[name][0]
        if shutil.which(tool) is None:
            return False, "not installed"
        state = providers.signed_in(name)
        return (True, "signed in") if state else (state is None, "cannot tell" if state is None else "not signed in")
    env = key_env(name)
    if os.environ.get(env or ""):
        return True, f"key in {env}"
    return (True, "key saved") if keys.get(name) else (False, "no key")


OPTIONS = {  # name: what it means
    "tries": "how many times the AI may try (1-10)",
    "apply": "write a passing fix into the project by itself (yes/no)",
    "test": "test command run after each try (empty = from experiment.toml)",
}


def _shown(mine: settings.Settings, option: str) -> str:
    if option == "tries":
        return str(mine.tries)
    if option == "apply":
        return "yes" if mine.apply else "no"
    return mine.test or "from experiment.toml"


def _set(mine: settings.Settings, option: str, value: str) -> settings.Settings:
    value = value.strip()
    if option == "tries":
        if not value.isdigit() or not 1 <= int(value) <= 10:
            raise ValueError("tries must be a number from 1 to 10")
        return dataclasses.replace(mine, tries=int(value))
    if option == "apply":
        if value.lower() not in ("yes", "no", "y", "n", "true", "false", "on", "off"):
            raise ValueError("apply must be yes or no")
        return dataclasses.replace(mine, apply=value.lower() in ("yes", "y", "true", "on"))
    return dataclasses.replace(mine, test=value or None)


def run(action: list[str]) -> int:
    file = settings.create()
    mine = settings.load()
    if action == ["edit"]:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or next(
            (e for e in ("nano", "vim", "vi", "notepad") if shutil.which(e)), None)
        if editor:
            subprocess.run([*shlex.split(editor), str(file)])
        print(f"settings: {file}")
        return 0
    if action and action[0] in OPTIONS:  # `ruledrift config tries 5`
        if len(action) < 2 and action[0] != "test":
            print(f"{action[0]} = {_shown(mine, action[0])}   ({OPTIONS[action[0]]})")
            return 0
        mine = _set(mine, action[0], " ".join(action[1:]))
        settings.save(mine)
        print(green(f"✓ {action[0]} = {_shown(mine, action[0])}"))
        return 0
    if action:  # `ruledrift config deepseek` or `ruledrift config deepseek:deepseek-reasoner`
        if action[0].split(":")[0] not in providers.NAMES:
            raise ValueError(f"unknown provider {action[0]!r}; use one of: {', '.join(providers.NAMES)}")
        provider = action[0]
    elif sys.stdin.isatty():
        provider = _menu(mine)
        if provider is None:
            return 0
        if provider in OPTIONS:
            value = input(f"{provider}: {OPTIONS[provider]}. Now {_shown(mine, provider)}. New value: ")
            if not value.strip() and provider != "test":
                return 0
            mine = _set(mine, provider, value)
            settings.save(mine)
            print(green(f"✓ {provider} = {_shown(mine, provider)}"))
            return 0
    else:
        print(f"provider: {mine.provider or 'not set'}\nsettings: {file}")
        return 0
    settings.save(dataclasses.replace(mine, provider=provider))
    return 0 if _connect(provider.split(":")[0]) else 1


def _menu(mine: settings.Settings) -> str | None:
    now = (mine.provider or "").split(":")[0]
    print("Which AI fixes the code?\n")
    for n, (name, label, _) in enumerate(CHOICES, 1):
        ok, text = status(name, mine.keys)
        mark = green(f"✓ {text}") if ok else red(f"✗ {text}")
        print(f"  {n}. {label:<36} {mark}" + ("   <- now" if name == now else ""))
    print("\nSettings")
    options = list(OPTIONS)
    for n, option in enumerate(options, len(CHOICES) + 1):
        print(f"  {n:>2}. {option:<6} {_shown(mine, option):<29} {OPTIONS[option].split(' (')[0]}")
    last = len(CHOICES) + len(options)
    pick = input("\ntype a number and press Enter (just Enter = no change): ").strip()
    if not pick:
        return None
    if not pick.isdigit() or not 1 <= int(pick) <= last:
        raise ValueError(f"pick a number from 1 to {last}")
    n = int(pick)
    return CHOICES[n - 1][0] if n <= len(CHOICES) else options[n - len(CHOICES) - 1]


def _connect(name: str) -> bool:
    """Say whether `name` works now; if not, offer to connect it and list the steps in red."""
    label = _LABEL[name]
    mine = settings.load()
    ok, text = status(name, mine.keys)
    if ok:
        print(green(f"✓ {label} is ready. Now run: ruledrift fix"))
        return True
    tty = sys.stdin.isatty()
    if name in providers.CLIS:
        tool = providers.CLIS[name][0]
        login = providers.LOGIN[tool]
        if text == "not installed":
            install = _HOW[name]
            needs = install.split()[0]  # npm or curl
            if tty and shutil.which(needs) and input(f"{tool} is not installed. Install it now with `{install}`? "
                                                     "(Enter = yes, n = later): ").strip().lower() not in ("n", "no"):
                subprocess.run(install, shell=True)  # a fixed command from CHOICES, never user input
            if shutil.which(tool) is None:
                print(red(f"✗ {label} is not connected: the {tool} program is not installed. Do this:\n"
                          f"  1. install it:  {install}" + ("" if shutil.which(needs) else f"   (needs {needs})")
                          + f"\n  2. sign in:     {login}\n  3. run again:   ruledrift config"))
                return False
            text = "not signed in" if not providers.signed_in(name) else "signed in"
            if text == "signed in":
                print(green(f"✓ {label} is ready. Now run: ruledrift fix"))
                return True
        if tty and input(f"Not signed in to {tool}. Sign in now? (Enter = yes, n = later): ").strip().lower() not in ("n", "no"):
            if tool == "gemini":
                print("Gemini opens: choose 'Login with Google', finish in the browser, then type /quit")
            subprocess.run(shlex.split(login))
            if status(name, settings.load().keys)[0]:
                print(green(f"✓ {label} is ready. Now run: ruledrift fix"))
                return True
        print(red(f"✗ {label} is not connected: you are not signed in to {tool}. Do this:\n"
                  f"  1. sign in:   {login}" + ("   (choose 'Login with Google', then /quit)" if tool == "gemini" else "")
                  + "\n  2. check:     ruledrift config\n  3. then:      ruledrift fix"))
        return False
    print(red(f"✗ {label} is not connected: no API key. Do this:\n"
              f"  1. open {_HOW[name]}\n  2. create a key and copy it\n  3. paste it below"))
    key = getpass.getpass(f"{label} API key (hidden, Enter = later): ").strip() if tty else ""
    if key:
        settings.save(dataclasses.replace(mine, keys={**mine.keys, name: key}))
        print(green(f"✓ {label} key saved. Now run: ruledrift fix"))
        return True
    print(red(f"✗ still no key. Later: ruledrift config {name}   (or set {key_env(name)})"))
    return False
