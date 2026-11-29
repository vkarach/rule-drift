import argparse
import sys
from pathlib import Path

from . import __version__, config as config_mod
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

  ruledrift check            check the project in this folder (or: ruledrift check PATH)
  ruledrift fix              let an AI fix what check found (asks which AI the first time)
  ruledrift config           change which AI fixes, or add an API key

More: ruledrift check -h, ruledrift fix -h
"""


def main(argv: list[str] | None = None) -> int:
    _write_utf8(sys.stdout, sys.stderr)
    parser = argparse.ArgumentParser(prog="ruledrift")
    parser.add_argument("-V", "--version", action="version", version=f"ruledrift {__version__}")
    sub =parser.add_subparsers(dest="command")
    check = sub.add_parser("check", help="check a project or a file")
    check.add_argument("path", type=Path, nargs="?", default=Path("."), help="project folder or file (default: .)")
    check.add_argument("--config", type=Path)
    check.add_argument("--out", type=Path, default=Path("ruledrift-out"))
    check.add_argument("--base", metavar="REV", help="judge only findings touched since this git revision")
    check.add_argument("--no-cache", action="store_true", help="parse every file again")
    check.add_argument("--verify-repro", action="store_true", help="run twice without the cache and compare report.json")
    check.add_argument("--experiment", action="store_true",
                       help="run the project tests and probes from experiment.toml in a temporary copy")
    check.add_argument("--experiment-env", metavar="NAME", action="append", default=[],
                       help="also give the experiment this environment variable (repeatable)")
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
    fix.add_argument("-v", "--verbose", action="store_true", help="show every try and the files sent")
    fix.add_argument("--undo", action="store_true", help="put back the files the last kept fix changed")
    fix.add_argument("--all", action="store_true",
                     help="fix every problem in the project, not only those your changes since HEAD brought in")
    sub.add_parser("mcp", help="run as an MCP server for AI agents (stdio)")
    config = sub.add_parser("config", help="choose who fixes: a menu, `config NAME`, or `config edit`")
    config.add_argument("action", nargs="*", help="a provider name to switch to, or `edit`")
    words = sys.argv[1:] if argv is None else argv
    commands = {"check", "compare", "fix", "config", "mcp"}
    if len(words) >= 2 and words[0] in commands and words[1] in commands and not Path(words[1]).exists():
        path = " ".join(words[2:]) or "."
        sys.stderr.write(f"ruledrift: one command at a time:\n  ruledrift check {path}   see the problems\n"
                         f"  ruledrift fix {path}     let an AI fix them\n")
        return 2
    args = parser.parse_args(argv)

    if args.command is None:
        sys.stdout.write(START)
        return 0
    try:
        if args.command == "compare":
            return _compare(args)
        if args.command == "fix":
            return _fix(args)
        if args.command == "mcp":
            from . import mcp_server
            return mcp_server.serve()
        if args.command == "config":
            try:
                from .fix import setup
                return setup.run(args.action)
            except (EOFError, KeyboardInterrupt):
                print("\ncancelled, nothing changed", file=sys.stderr)
                return 1
        if not args.path.exists():
            raise FileNotFoundError(f"path does not exist: {args.path}")
        cfg, headlines = config_mod.for_check(args.path, args.config, args.base)
        cache = None if args.no_cache or args.verify_repro else Cache(project_dir(args.path), cfg)
        report = pipeline.run(args.path, cfg, args.base, cache, _cannot_read, headlines)
        if args.experiment:  # runs project code, so only on request
            report.experiment = run_experiment(args.path, report.findings, args.experiment_env)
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
        return 2 if report.incomplete else risk.exit_code(report.risk, cfg.fail_on)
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
    return 2 if any(r.incomplete for r in reports) else 0


def _fix(args: argparse.Namespace) -> int:
    from .experiment.spec import load as load_spec
    from .fix import loop, providers, settings, setup

    root = project_dir(args.path)
    if not root.is_dir():
        raise FileNotFoundError(f"path does not exist: {args.path}")
    if args.undo:
        undone = loop.undo(root)
        print(f"undone: {', '.join(undone)}" if undone else "nothing to undo")
        return 0
    mine = settings.load()
    provider = args.provider or mine.provider
    if not provider:  # first run: the menu, when there is a person to ask
        setup.run([])
        mine = settings.load()
        provider = mine.provider
    if not provider:
        raise ValueError("no AI chosen: run `ruledrift config` once, or pass --provider claude-cli")
    ask = providers.get(provider, mine.keys)
    test = args.test or mine.test
    if test is None and (spec := load_spec(root)) is not None:
        test = spec.test_command
    base = None if args.all else _head_or_none(root)
    who = setup.LABELS.get(provider.split(":")[0], provider)
    asked: list[list[str]] = []

    def on_send(files: list[str]) -> None:
        if not asked:
            print(f"fixing with {who}…", flush=True)
        asked.append(files)
        if args.verbose:
            print(f"   sent {', '.join(files)}", file=sys.stderr)

    cfg, _ = config_mod.for_check(root, base=base)
    result = loop.repair(root, cfg, ask, args.tries or mine.tries, test, on_send, base)
    if result.incomplete:
        print(result.reason)
        return 2
    if result.reason == "nothing to fix":
        print(setup.green("✓ nothing to fix") + " — check PASSED")
        return 0
    if args.verbose:
        for n, step in enumerate(result.steps):
            wrote = f" → wrote {', '.join(step.wrote) or 'nothing'}" if n < len(result.steps) - 1 else ""
            print(f"   try {n}: {step.verdict} · tests {step.tests}{wrote}")
    answers = len(asked)
    count = f"{result.problems} problem{'s' * (result.problems != 1)}, {answers} {'try' if answers == 1 else 'tries'}"
    partial = bool(result.opinions) and result.reason.startswith("the AI did not fix")
    print()
    if result.fixed:
        print(setup.green("✓ FIXED") + f" — {count}")
    elif partial:
        print(setup.yellow("? NOT FIXED") + f" — {count}: {who} did not fix {len(result.opinions)}")
    else:
        loop.undo(root, result.saved)
        print(setup.red("✗ NOT FIXED") + f" — {count}: {result.reason}")
        print("   files    back as they were")
        print("   next     another AI: ruledrift config · more tries: ruledrift fix --tries 5")
        return 1
    for opinion in result.opinions:
        _print_opinion(opinion, who)
    if partial and not result.changed:
        return 1
    if partial:
        print()
    if not result.changed:
        return 0
    _print_changes(root, result, test)
    keep = args.apply or mine.apply
    if not keep and sys.stdin.isatty():
        try:
            keep = input("\nKeep the changes? [y/n] ").strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            keep = False
    if keep:
        print(setup.green("✓ kept") + " · undo: ruledrift fix --undo")
    else:
        loop.undo(root, result.saved)
        print("undone · files are as before" + ("" if sys.stdin.isatty() else " · keep a fix with --apply"))
    return 0 if result.fixed else 1


def _head_or_none(root: Path) -> str | None:
    """HEAD when the project has git history; otherwise None, and every problem is fixed."""
    try:
        changes.resolve(root, "HEAD")
    except Exception:  # not a git repository or no commit yet
        return None
    return "HEAD"


def _print_opinion(opinion, who: str) -> None:
    """The model answered NOT A PROBLEM or CANNOT FIX: show where, why, and what a person does next."""
    from .fix import setup

    where = ", ".join(f"{c.loc.file}:{c.loc.start_line}" for c in opinion.finding.locations)
    print()
    if opinion.kind == "NOT A PROBLEM":
        print(setup.yellow(f"   ? {who} thinks this is not a problem") + f"  [{opinion.finding.rule}]")
        print(f"     where    {where}")
        print(f"     why      {opinion.why}")
        print(f'     if so    add to ruledrift.toml: ignore = ["{opinion.finding.id}"]   (you decide, not the AI)')
    else:
        print(setup.red(f"   ✗ {who} cannot fix this") + f"  [{opinion.finding.rule}]")
        print(f"     where    {where}")
        print(f"     why      {opinion.why}")
        print("     next     fix it by hand, then: ruledrift check")


def _print_changes(root: Path, result, test: str | None) -> None:
    """Changed files and the diff page, as clickable links, and the test result."""
    from .fix import loop, setup

    diff_path = (root / loop.OUT / loop.HTML).resolve()
    try:
        shown = str(diff_path.relative_to(Path.cwd()))
    except ValueError:
        shown = str(diff_path)
    print("   changed  " + ", ".join(setup.link(root / name, name) for name in sorted(result.changed)))
    print(f"   changes  {setup.link(diff_path, shown)}  (Ctrl+click to open)")
    print(f"   tests    {result.steps[-1].tests}" if test else '   tests    not set  (ruledrift config test "pytest -q")')


def _write_utf8(*streams) -> None:
    for stream in streams:
        if hasattr(stream, "reconfigure"):  # replaced streams may be plain text buffers
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def _cannot_read(path: str, exc: OSError) -> None:
    print(f"ruledrift: error: cannot read {path}: {exc.strerror}", file=sys.stderr)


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
    extra += [f"--experiment-env={name}" for name in args.experiment_env]
    return [str(args.path), "--no-cache", *extra]


if __name__ == "__main__":
    sys.exit(main())
