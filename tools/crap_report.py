"""Measure RuleDrift branch coverage and rank functions by CRAP score."""

import os
from pathlib import Path
import subprocess
import sys


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    sources = "src/ruledrift"
    report_dir = root / "target/coverage/python"
    report_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "COVERAGE_FILE": str(report_dir / ".coverage")}
    coverage = [sys.executable, "-m", "coverage"]

    try:
        subprocess.run(
            [*coverage, "run", "--branch", f"--source={sources}", "-m", "pytest"],
            cwd=root,
            env=env,
            check=True,
        )
        subprocess.run(
            [*coverage, "lcov", "-o", str(report_dir / "lcov.info")],
            cwd=root,
            env=env,
            check=True,
        )
        subprocess.run(
            [*coverage, "json", "-o", str(report_dir / "coverage.json")],
            cwd=root,
            env=env,
            check=True,
        )
        subprocess.run(
            ["crapper", "--use-existing-coverage", sources],
            cwd=root,
            check=True,
        )
    except subprocess.CalledProcessError as error:
        return error.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
