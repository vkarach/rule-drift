import argparse
import sys
from pathlib import Path

from . import config as config_mod
from . import pipeline, repro, risk
from .cache import Cache
from .report.json_report import to_json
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
    args = parser.parse_args(argv)

    try:
        if not args.path.exists():
            raise FileNotFoundError(f"path does not exist: {args.path}")
        cfg = config_mod.load(args.path, args.config)
        cache = None if args.no_cache or args.verify_repro else Cache(project_dir(args.path), cfg)
        report = pipeline.run(args.path, cfg, args.base, cache, on_unreadable=_cannot_read)
        if cache:
            _save(cache)
        report_file = args.out / "report.json"
        args.out.mkdir(parents=True, exist_ok=True)
        report_file.write_text(to_json(report), encoding="utf-8", newline="\n")
        text = to_text(report, cfg.fail_on, use_color())
        if args.verify_repro:
            digest = repro.verify(report_file.read_bytes(), _rerun_args(args))
            text += f"reproducible: report.json sha256 {digest}\n"
        sys.stdout.write(text)
        return 2 if report.unreadable else risk.exit_code(report.risk, cfg.fail_on)
    except Exception as exc:  # exit code 2 = tool error
        sys.stderr.write(not_checked(str(exc), use_color(sys.stderr)))
        return 2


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
    print(f"cache: {cache.reused} files reused, {cache.parsed} parsed", file=sys.stderr)


def _rerun_args(args: argparse.Namespace) -> list[str]:
    # every option that changes report.json has to be repeated here
    extra = ["--config", str(args.config)] if args.config else []
    extra += [f"--base={args.base}"] if args.base else []
    return [str(args.path), "--no-cache", *extra]


if __name__ == "__main__":
    sys.exit(main())
