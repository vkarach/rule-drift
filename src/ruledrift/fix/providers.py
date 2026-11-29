"""Where the patch text comes from: a logged-in CLI or an HTTP API.

Every provider is `ask(system, prompt) -> str`. Keys come only from environment variables.
"""
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

Ask = Callable[[str, str], str]
TIMEOUT = 600


def command(argv: list[str]) -> list[str]:
    """argv with the program's full path: on Windows `claude` is `claude.cmd`, which starts only by full path."""
    path = shutil.which(argv[0])
    return [path, *argv[1:]] if path else argv


@dataclass(frozen=True)
class Api:
    url: str
    key_env: str
    model: str


# OpenAI-compatible chat endpoints
APIS = {
    "openai": Api("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY", "gpt-4.1-mini"),
    "deepseek": Api("https://api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY", "deepseek-chat"),
    "gemini": Api("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                  "GEMINI_API_KEY", "gemini-2.5-flash"),
}
ANTHROPIC = Api("https://api.anthropic.com/v1/messages", "ANTHROPIC_API_KEY", "claude-sonnet-5-5")

# Logged-in command line tools: no key, the user's own account. Tools are off, the prompt goes on stdin.
CLIS = {
    "claude-cli": ["claude", "-p", "--tools", ""],
    "gemini-cli": ["gemini", "--approval-mode", "plan", "-p", ""],
    "codex-cli": ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "-"],
}
LOGIN = {"claude": "claude auth login", "gemini": "gemini", "codex": "codex login"}


def signed_in(name: str) -> bool | None:
    """Is the command line tool behind `name` signed in? None when it cannot be told."""
    tool = CLIS[name][0]
    if shutil.which(tool) is None:
        return False
    try:
        if tool == "claude":
            done = subprocess.run(command([tool, "auth", "status"]), capture_output=True, text=True, timeout=20)
            return done.returncode == 0 and '"loggedIn": true' in done.stdout
        if tool == "codex":
            return subprocess.run(command([tool, "login", "status"]), capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None
    home = Path(os.environ.get("GEMINI_CLI_HOME", Path.home())) / ".gemini"  # gemini keeps its Google login here
    return (home / "oauth_creds.json").is_file() or bool(os.environ.get("GEMINI_API_KEY"))
NAMES = sorted([*APIS, "anthropic", *CLIS])


def get(spec: str, keys: dict[str, str] | None = None) -> Ask:
    """`deepseek`, `openai:gpt-4.1`, `anthropic:claude-opus-5-5`, `claude-cli` ..."""
    name, _, model = spec.partition(":")
    if name in CLIS:
        return _cli(CLIS[name], model)
    if name == "anthropic":
        return _anthropic(_key(ANTHROPIC, (keys or {}).get(name)), model or ANTHROPIC.model)
    if name in APIS:
        api = APIS[name]
        return _openai(api.url, _key(api, (keys or {}).get(name)), model or api.model)
    raise ValueError(f"unknown provider {name!r}; use one of: {', '.join(NAMES)}")


def _key(api: Api, saved: str | None) -> str:
    key = os.environ.get(api.key_env, "").strip() or (saved or "").strip()
    if not key:
        raise ValueError(f"no key: set {api.key_env} or add it under [keys] in `ruledrift config`")
    return key


def _post(url: str, headers: dict, body: dict) -> dict:
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:  # the body says why (bad key, quota), never echo the key
        raise RuntimeError(f"{url.split('/')[2]}: HTTP {exc.code}: {exc.read()[:300].decode(errors='replace')}") from None


def _openai(url: str, key: str, model: str) -> Ask:
    headers = {"Authorization": f"Bearer {key}"}

    def ask(system: str, prompt: str) -> str:
        data = _post(url, headers, {"model": model, "temperature": 0.1, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": prompt}]})
        return data["choices"][0]["message"]["content"]
    return ask


def _anthropic(key: str, model: str) -> Ask:
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}

    def ask(system: str, prompt: str) -> str:
        data = _post(ANTHROPIC.url, headers, {"model": model, "max_tokens": 16000, "system": system,
                                              "messages": [{"role": "user", "content": prompt}]})
        return "".join(part.get("text", "") for part in data["content"])
    return ask


def _cli(argv: list[str], model: str) -> Ask:
    if shutil.which(argv[0]) is None:
        raise ValueError(f"{argv[0]} is not installed or not on PATH")
    if model:
        argv = [*argv[:1], *(["-m", model] if argv[0] != "claude" else ["--model", model]), *argv[1:]]

    def ask(system: str, prompt: str) -> str:
        # an empty folder as cwd: the tool sees only what we send
        with tempfile.TemporaryDirectory(prefix="ruledrift-ask-") as empty:
            done = subprocess.run(command(argv), input=f"{system}\n\n{prompt}", capture_output=True,
                                  encoding="utf-8", errors="replace", cwd=empty, timeout=TIMEOUT)
        if done.returncode != 0:
            raise RuntimeError(f"{argv[0]} failed ({done.returncode}); is it signed in? run `{LOGIN[argv[0]]}` "
                               f"once. {done.stderr.strip()[-300:]}")
        return done.stdout
    return ask
