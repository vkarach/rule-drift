import argparse
import sys
from pathlib import Path

from . import config as config_mod
from . import changes, pipeline, repro, risk, stats
from .cache import Cache
from .report.compare_report import names_for, to_compare, to_compare_json
from .report.agent_report import to_agent
from .experiment.run import run_experiment
from .report.json_report import to_json
from .report.sarif_report import to_sarif
from .report.text_report import not_checked, to_text, use_color
from .source import project_dir


START = """RuleDrift finds copies of one business rule that no longer agree.

  ruledrift check .          check the project in this folder
  ruledrift fix              let an AI fix what check found (asks which AI the first time)
  ruledrift config           change which AI fixes, or add an API key

More: ruledrift check -h, ruledrift fix -h
"""


def main(argv: list[str] | None = None) -> int:
    _write_utf8(sys.stdout, sys.stderr)
    parser = argparse.ArgumentParser(prog="ruledrift")
    sub = parser.add_subparsers(dest="command")
    check = sub.add_parser("check", help="check a project or a file")
    check.add_argument("path", type=Path)
    check.add_argument("--config", type=Path)
    check.add_argument("--out", type=Path, default=Path("ruledrift-out"))
    check.add_argument("--base", metavar="REV", help="judge only findings touched since this git revision")
    check.add_argument("--no-cache", action="store_true", help="parse every file again")
    check.add_argument("--verify-repro", action="store_true", help="run twice without the cache and compare report.json")
    check.add_argument("--experiment", action="store_true",
                       help="run the project tests and probes from experiment.toml in a temporary copy")
    check.add_argument("--format", choices=["text", "agent"], default="text", help="console output style")
    check.add_argument("-v", "--verbose", action="store_true",
                       help="add code statistics, analysis limits, version and cache lines")
    compare = sub.add_parser("compare", help="compare two projects or files side by side")
    compare.add_argument("path_a", type=Path)
    compare.add_argument("path_b", type=Path)
    compare.add_argument("--out", type=Path, default=Path("ruledrift-out"))
    compare.add_argument("--verify-repro", action="store_true", help="rerun each side and compare report.json")
    fix = sub.add_parser("fix", help="let an AI model fix what check blocks; check and tests decide")
    fix.add_argument("path", type=Path, nargs="?", default=Path("."), help="project folder or a file in it (default: .)")
    fix.add_argument("--provider", metavar="NAME[:MODEL]",
                     help="claude-cli, gemini-cli, codex-cli (your login); openai, anthropic, deepseek, "
                          "gemini (API key from the environment)")
    fix.add_argument("--tries", type=int, help="model answers at most (default 3)")
    fix.add_argument("--test", metavar="COMMAND", help="test command; default: test_command from experiment.toml")
    fix.add_argument("--apply", action="store_true", help="write the fix into the project when it passes")
    config = sub.add_parser("config", help="choose who fixes: a menu, `config NAME`, or `config edit`")
    config.add_argument("action", nargs="*", help="a provider name to switch to, or `edit`")
    args = parser.parse_args(argv)

    if args.command is None:
        sys.stdout.write(START)
        return 0
    try:
        if args.command == "compare":
            return _compare(args)
        if args.command == "fix":
            return _fix(args)
        if args.command == "config":
            try:
                return _config(args.action)
            except (EOFError, KeyboardInterrupt):
                print("\ncancelled, nothing changed", file=sys.stderr)
                return 1
        if not args.path.exists():
            raise FileNotFoundError(f"path does not exist: {args.path}")
        cfg = (_base_config(args.path, args.base) if args.base and args.config is None
               else config_mod.load(args.path, args.config))
        cache = None if args.no_cache or args.verify_repro else Cache(project_dir(args.path), cfg)
        report = pipeline.run(args.path, cfg, args.base, cache, on_unreadable=_cannot_read)
        if args.experiment:  # runs project code, so only on request
            report.experiment = run_experiment(args.path, report.findings)
        if cache:
            _save(cache)
        report_file = args.out / "report.json"
        args.out.mkdir(parents=True, exist_ok=True)
        report_file.write_text(to_json(report), encoding="utf-8", newline="\n")
        (args.out / "report.sarif").write_text(to_sarif(report), encoding="utf-8", newline="\n")
        text = (to_agent(report, cfg.fail_on) if args.format == "agent"
                else to_text(report, cfg.fail_on, use_color(),
                             stats.rows(stats.collect(args.path, cfg)) if args.verbose else None))
        if args.verify_repro:
            digest = repro.verify(report_file.read_bytes(), _rerun_args(args))
            text += f"reproducible: report.json sha256 {digest}\n"
        sys.stdout.write(text)
        if cache and args.verbose:  # after the report, so the verdict stays the first line in a terminal
            sys.stdout.flush()
            print(f"cache: {cache.reused} files reused, {cache.parsed} parsed", file=sys.stderr)
        return 2 if report.unreadable else risk.exit_code(report.risk, cfg.fail_on)
    except Exception as exc:  # exit code 2 = tool error
        sys.stderr.write(not_checked(str(exc), use_color(sys.stderr)))
        return 2


def _compare(args: argparse.Namespace) -> int:
    reports, fail_on = [], []
    for path in (args.path_a, args.path_b):
        if not path.exists():
            raise FileNotFoundError(f"path does not exist: {path}")
        cfg = config_mod.load(path)
        reports.append(pipeline.run(path, cfg, on_unreadable=_cannot_read))
        fail_on.append(cfg.fail_on)
    names = names_for(args.path_a, args.path_b)
    args.out.mkdir(parents=True, exist_ok=True)
    compare_json = to_compare_json(*reports, names, tuple(fail_on))
    (args.out / "compare.json").write_text(compare_json, encoding="utf-8", newline="\n")
    text = to_compare(*reports, names, tuple(fail_on), use_color())
    if args.verify_repro:  # each side must give the same report.json as a fresh `check`
        for name, path, report in zip(names, (args.path_a, args.path_b), reports):
            digest = repro.verify(to_json(report).encode("utf-8"), [str(path), "--no-cache"])
            text += f"reproducible: {name} report.json sha256 {digest}\n"
    sys.stdout.write(text)
    return 2 if any(r.unreadable for r in reports) else 0


def _fix(args: argparse.Namespace) -> int:
    from .experiment.spec import load as load_spec
    from .fix import loop, providers, settings

    root = project_dir(args.path)
    if not root.is_dir():
        raise FileNotFoundError(f"path does not exist: {args.path}")
    mine = settings.load()
    provider = args.provider or mine.provider
    if not provider and sys.stdin.isatty():
        print("First run: choose which AI fixes the code. You can change it later with `ruledrift config`.\n")
        _config([])
        mine = settings.load()
        provider = mine.provider
    if not provider:
        raise ValueError("no AI chosen: run `ruledrift config` once, or pass --provider claude-cli")
    ask = providers.get(provider, mine.keys)
    test = args.test or mine.test
    if test is None and (spec := load_spec(root)) is not None:
        test = spec.test_command
    def on_send(files: list[str]) -> None:
        print(f"ruledrift: sending to {provider}: {', '.join(files)}", file=sys.stderr)

    result = loop.repair(root, config_mod.load(root), ask, args.tries or mine.tries, test, on_send)
    for n, step in enumerate(result.steps):
        wrote = f" -> model wrote {', '.join(step.wrote) or 'nothing'}" if step.wrote or n < len(result.steps) - 1 else ""
        print(f"try {n}: {step.verdict.removeprefix('RULEDRIFT ')} · tests {step.tests}{wrote}")
    print(("✓ FIXED — " if result.fixed else "✗ NOT FIXED — ") + result.reason)
    if not result.fixed:
        print("nothing written. Try another AI (ruledrift config) or more tries: ruledrift fix --tries 5")
    if result.diff:
        print(result.diff, end="")
    if result.fixed and result.changed:
        if args.apply or mine.apply:
            loop.apply(root, result.changed)
            print(f"written: {', '.join(sorted(result.changed))}")
        else:
            print("\nnothing written yet. To keep this fix: ruledrift fix --apply")
    return 0 if result.fixed else 1


def _config(action: list[str]) -> int:
    import dataclasses
    import getpass
    import os
    import shutil
    import subprocess

    from .fix import providers, settings

    choices = [
        ("claude-cli", "Claude    - the account you use in Claude Code, no key"),
        ("gemini-cli", "Gemini    - your Google account, no key"),
        ("codex-cli", "GPT       - your ChatGPT account, no key"),
        ("deepseek", "DeepSeek  - API key from platform.deepseek.com/api_keys"),
        ("openai", "OpenAI    - API key from platform.openai.com/api-keys"),
        ("gemini", "Gemini    - API key from aistudio.google.com/apikey"),
        ("anthropic", "Claude    - API key from console.anthropic.com"),
    ]
    file = settings.create()
    mine = settings.load()
    if action == ["edit"]:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or next(
            (e for e in ("nano", "vim", "vi", "notepad") if shutil.which(e)), None)
        if editor:
            subprocess.run([*editor.split(), str(file)])
        print(f"settings: {file}")
        return 0
    if action:  # `ruledrift config deepseek` or `ruledrift config deepseek:deepseek-reasoner`
        if action[0].split(":")[0] not in providers.NAMES:
            raise ValueError(f"unknown provider {action[0]!r}; use one of: {', '.join(providers.NAMES)}")
        provider = action[0]
    elif sys.stdin.isatty():
        print("Which AI should fix the code?" + (f" (now: {mine.provider})" if mine.provider else "") + "\n")
        for n, (name, what) in enumerate(choices, 1):
            print(f"  {n}. {what}" + ("   <- now" if mine.provider and mine.provider.split(':')[0] == name else ""))
        pick = input("\ntype a number and press Enter" + (" (just Enter keeps it): " if mine.provider else ": ")).strip()
        if not pick:
            return 0
        if not pick.isdigit() or not 1 <= int(pick) <= len(choices):
            raise ValueError(f"pick a number from 1 to {len(choices)}")
        provider = choices[int(pick) - 1][0]
    else:
        print(f"provider: {mine.provider or 'not set'}\nsettings: {file}")
        return 0
    keys = dict(mine.keys)
    name = provider.split(":")[0]
    env = providers.ANTHROPIC.key_env if name == "anthropic" else getattr(providers.APIS.get(name), "key_env", None)
    if env and not os.environ.get(env) and sys.stdin.isatty():
        key = getpass.getpass(f"{name} API key (hidden; Enter keeps the saved one): ").strip()
        if key:
            keys[name] = key
    settings.save(dataclasses.replace(mine, provider=provider, keys=keys))
    print(f"saved: {provider}")
    if name in providers.CLIS:
        _sign_in(name, providers)
    if env and not os.environ.get(env) and name not in keys:
        print(f"no key yet: run `ruledrift config {name}` in a terminal, or set {env}")
    return 0


def _sign_in(name: str, providers) -> None:
    import shlex
    import shutil
    import subprocess

    tool = providers.CLIS[name][0]
    if shutil.which(tool) is None:
        print(f"{tool} is not installed. Install it first, then run `ruledrift config` again.")
        return
    state = providers.signed_in(name)
    if state:
        print(f"✓ already signed in to {tool}. Now run: ruledrift fix")
        return
    command = providers.LOGIN[tool]
    if not sys.stdin.isatty():
        print(f"not signed in yet: run `{command}`")
        return
    if input(f"Not signed in to {tool}. Sign in now? (Enter = yes, n = later): ").strip().lower() in ("n", "no"):
        print(f"later: run `{command}`")
        return
    if tool == "gemini":
        print("Gemini opens: choose 'Login with Google', finish in the browser, then type /quit")
    subprocess.run(shlex.split(command))
    ok = providers.signed_in(name)
    print(f"✓ signed in. Now run: ruledrift fix" if ok else f"still not signed in; try again: {command}")


def _write_utf8(*streams) -> None:
    for stream in streams:
        if hasattr(stream, "reconfigure"):  # replaced streams may be plain text buffers
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def _cannot_read(path: str, exc: OSError) -> None:
    print(f"ruledrift: error: cannot read {path}: {exc.strerror}", file=sys.stderr)


def _base_config(path: Path, base: str) -> config_mod.Config:
    """Settings as they were in the base revision: a patch must not be able to relax its own gate."""
    folder = project_dir(path)
    name = config_mod.CONFIG_NAME
    found = changes.files_at(folder, changes.resolve(folder, base), lambda paths: [p for p in paths if p == name])
    text = found[0][1].decode("utf-8") if found else None
    current = folder / name
    if current.is_file() and current.read_text(encoding="utf-8") != (text or ""):
        print(f"ruledrift: note: {name} differs from {base}; the {base} version is used", file=sys.stderr)
    return config_mod.parse(text, f"{base}:{name}") if text is not None else config_mod.Config()


def _save(cache: Cache) -> None:
    try:
        cache.save()
    except OSError as exc:  # a read-only project must still be checkable
        print(f"ruledrift: warning: cache not saved: {exc}", file=sys.stderr)


def _rerun_args(args: argparse.Namespace) -> list[str]:
    # every option that changes report.json has to be repeated here
    extra = ["--config", str(args.config)] if args.config else []
    extra += [f"--base={args.base}"] if args.base else []
    extra += ["--experiment"] if args.experiment else []
    return [str(args.path), "--no-cache", *extra]


if __name__ == "__main__":
    sys.exit(main())
