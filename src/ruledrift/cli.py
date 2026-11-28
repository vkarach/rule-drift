import argparse
import sys
from pathlib import Path

from . import config as config_mod
from . import pipeline, risk
from .report.json_report import to_json
from .report.text_report import to_text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ruledrift")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check a project or a file")
    check.add_argument("path", type=Path)
    check.add_argument("--config", type=Path)
    check.add_argument("--out", type=Path, default=Path("ruledrift-out"))
    args = parser.parse_args(argv)

    try:
        if not args.path.exists():
            raise FileNotFoundError(args.path)
        cfg = config_mod.load(args.config or args.path / "ruledrift.toml")
        report = pipeline.run(args.path, cfg)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.json").write_text(to_json(report), encoding="utf-8", newline="\n")
    except Exception as exc:  # exit code 2 = tool error
        print(f"ruledrift: error: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(to_text(report))
    return risk.exit_code(report.risk, cfg.fail_on)


if __name__ == "__main__":
    sys.exit(main())
