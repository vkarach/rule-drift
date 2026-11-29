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


def main(argv: list[str] | None = None) -> int:
    _write_utf8(sys.stdout, sys.stderr)
    parser = argparse.ArgumentParser(prog="ruledrift")
    sub = parser.add_subparsers(dest="command", required=True)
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
    fix.add_argument("path", type=Path)
    fix.add_argument("--provider", required=True, metavar="NAME[:MODEL]",
                     help="claude-cli, gemini-cli, codex-cli (your login); openai, anthropic, deepseek, "
                          "gemini (API key from the environment)")
    fix.add_argument("--tries", type=int, default=3, help="model answers at most (default 3)")
    fix.add_argument("--test", metavar="COMMAND", help="test command; default: test_command from experiment.toml")
    fix.add_argument("--apply", action="store_true", help="write the fix into the project when it passes")
    args = parser.parse_args(argv)

    try:
        if args.command == "compare":
            return _compare(args)
        if args.command == "fix":
            return _fix(args)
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
    from .fix import loop, providers

    root = project_dir(args.path)
    if not root.is_dir():
        raise FileNotFoundError(f"path does not exist: {args.path}")
    ask = providers.get(args.provider)
    test = args.test
    if test is None and (spec := load_spec(root)) is not None:
        test = spec.test_command
    def on_send(files: list[str]) -> None:
        print(f"ruledrift: sending to {args.provider}: {', '.join(files)}", file=sys.stderr)

    result = loop.repair(root, config_mod.load(root), ask, args.tries, test, on_send)
    for n, step in enumerate(result.steps):
        wrote = f" -> model wrote {', '.join(step.wrote) or 'nothing'}" if step.wrote or n < len(result.steps) - 1 else ""
        print(f"try {n}: {step.verdict.removeprefix('RULEDRIFT ')} · tests {step.tests}{wrote}")
    print(("✓ FIXED — " if result.fixed else "✗ NOT FIXED — ") + result.reason)
    if result.diff:
        print(result.diff, end="")
    if result.fixed and result.changed:
        if args.apply:
            loop.apply(root, result.changed)
            print(f"written: {', '.join(sorted(result.changed))}")
        else:
            print("nothing written; run again with --apply to keep this fix")
    return 0 if result.fixed else 1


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
