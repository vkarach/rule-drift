import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def verify(report: bytes, check_args: list[str]) -> str:
    if _rerun(check_args) != report:
        raise RuntimeError("reports differ between two runs")
    return hashlib.sha256(report).hexdigest()


def _rerun(check_args: list[str]) -> bytes:
    # a fresh process with another hash seed exposes set ordering that a second call would hide
    seed = "2" if os.environ.get("PYTHONHASHSEED") == "1" else "1"
    with tempfile.TemporaryDirectory() as out:
        run = subprocess.run(
            [sys.executable, "-m", "ruledrift", "check", *check_args, "--out", out],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
        )
        report = Path(out) / "report.json"
        if not report.is_file():
            raise RuntimeError(f"second run failed: {run.stderr.decode(errors='replace').strip()}")
        return report.read_bytes()
