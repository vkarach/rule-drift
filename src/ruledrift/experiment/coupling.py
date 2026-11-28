"""Zero-Config Behavioral Coupling Prover (built on Stage 4 X1 patcher).

Solves the classic Green CI Lies paradox WITHOUT requiring hand-written probes
or `experiment.toml`:
1. Copies the project into an isolated temporary workspace (original untouched).
2. Runs the existing pytest suite twice to confirm a stable Green CI baseline
   and records every passing test node ID.
3. Injects a deterministic 1-site canary negation into ONE detected rule copy
   (using `Fragment.span`) and emits its exact `unified_diff`.
4. Re-runs the existing test suite and measures exact Behavioral Coupling:
   - Patch A (1 shared rule): ALL channel tests fail (100% coupling -> 1 edit controls all paths).
   - Patch B (3 copied rules): ONLY 1 channel's tests fail while 2/3 stay silently GREEN
     (33% coupling -> 67% unpropagated blast radius!).
   - Dead/untested rule copy: 0 tests fail (0% coupling -> Green CI doesn't even test this copy!).
"""

from __future__ import annotations

import difflib
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..model import Fragment
from ..parsing import LANGUAGES, parse
from .patcher import PatchError

_PYTEST_RESULT_RE = re.compile(r"^(.+?::\S+)\s+(PASSED|FAILED|ERROR)\b")


@dataclass(frozen=True)
class CouplingResult:
    """Empirical blast-radius proof from mutating a single rule site."""

    target: str
    baseline_passed: tuple[str, ...]
    tests_reacted: tuple[str, ...]  # failed/errored when target site changed
    tests_silent: tuple[str, ...]  # stayed PASSED despite target site changing!
    coupling_ratio: float  # len(reacted) / len(baseline_passed)
    silent_ratio: float  # len(silent) / len(baseline_passed)
    unified_diff: str
    status: str  # "ok" | "baseline_failed" | "timeout" | "error"
    error: str = ""


def _build_canary_negation(fragment: Fragment, original_cond: str) -> str:
    """Deterministically invert a single condition site to probe behavioral coupling."""
    cond = original_cond.strip()
    if fragment.language == "python":
        return f"not ({cond})"
    if fragment.language in ("javascript", "typescript"):
        return f"!({cond})"
    raise PatchError(f"Unsupported language for canary coupling: {fragment.language!r}")


def _apply_canary_mutation(root: Path, fragment: Fragment) -> str:
    """Mutate `fragment.span` in `root` and return its POSIX unified diff."""
    target_path = root / fragment.loc.file
    if not target_path.is_file():
        raise PatchError(f"Target file not found in temp copy: {fragment.loc.file}")

    raw_bytes = target_path.read_bytes()
    start, end = fragment.span
    if start < 0 or end > len(raw_bytes) or start >= end:
        raise PatchError(f"Invalid byte span {fragment.span} in {fragment.loc.file}")

    orig_text = raw_bytes.decode("utf-8")
    orig_cond = raw_bytes[start:end].decode("utf-8")
    replacement = _build_canary_negation(fragment, orig_cond)

    mut_bytes = bytearray(raw_bytes)
    mut_bytes[start:end] = replacement.encode("utf-8")
    patched_bytes = bytes(mut_bytes)
    if fragment.language in LANGUAGES and parse(fragment.language, patched_bytes).root_node.has_error:
        raise PatchError(
            f"Canary mutation produced invalid syntax at {fragment.loc.file}:{fragment.loc.start_line}"
        )
    new_text = patched_bytes.decode("utf-8")
    target_path.write_bytes(patched_bytes)

    return "".join(
        difflib.unified_diff(
            orig_text.replace("\r\n", "\n").splitlines(keepends=True),
            new_text.replace("\r\n", "\n").splitlines(keepends=True),
            fromfile=f"a/{fragment.loc.file}",
            tofile=f"b/{fragment.loc.file}",
            lineterm="\n",
        )
    )


def _run_pytest_verbose(
    cwd: Path,
    test_args: tuple[str, ...],
    timeout: float,
) -> tuple[int, dict[str, str]]:
    """Run pytest with `-v --tb=no` and parse deterministic `{node_id: status}` map."""
    cmd = [sys.executable, "-m", "pytest", "-v", "--tb=no", "--no-header", *test_args]
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    outcomes: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        m = _PYTEST_RESULT_RE.match(line.strip())
        if m:
            outcomes[m.group(1)] = m.group(2)
    return proc.returncode, outcomes


def measure_coupling(
    project_root: Path,
    target: Fragment,
    *,
    test_args: tuple[str, ...] = (),
    timeout: float = 15.0,
) -> CouplingResult:
    """Empirically measure how much of the existing test suite reacts to editing `target`."""
    target_label = f"{target.loc.file}:{target.loc.start_line}"
    if target.symbol:
        target_label += f" ({target.symbol})"

    with tempfile.TemporaryDirectory(prefix="ruledrift-coupling-") as tmp:
        work = Path(tmp) / "project"
        shutil.copytree(
            project_root,
            work,
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", ".pytest_cache", ".ruledrift_cache"),
        )

        # Step 1: confirm baseline Green CI passes twice (deterministic stability check)
        try:
            rc1, base1 = _run_pytest_verbose(work, test_args, timeout)
            rc2, base2 = _run_pytest_verbose(work, test_args, timeout)
        except subprocess.TimeoutExpired:
            return CouplingResult(
                target=target_label,
                baseline_passed=(),
                tests_reacted=(),
                tests_silent=(),
                coupling_ratio=0.0,
                silent_ratio=0.0,
                unified_diff="",
                status="timeout",
                error=f"Baseline tests timed out after {timeout}s.",
            )

        passed1 = sorted(k for k, v in base1.items() if v == "PASSED")
        passed2 = sorted(k for k, v in base2.items() if v == "PASSED")
        if rc1 != 0 or rc2 != 0 or not passed1 or passed1 != passed2:
            return CouplingResult(
                target=target_label,
                baseline_passed=tuple(passed1),
                tests_reacted=(),
                tests_silent=(),
                coupling_ratio=0.0,
                silent_ratio=0.0,
                unified_diff="",
                status="baseline_failed",
                error="Baseline test suite did not pass reproducibly twice.",
            )

        # Step 2: apply 1-site canary mutation to target fragment only
        try:
            diff_text = _apply_canary_mutation(work, target)
        except PatchError as exc:
            return CouplingResult(
                target=target_label,
                baseline_passed=tuple(passed1),
                tests_reacted=(),
                tests_silent=(),
                coupling_ratio=0.0,
                silent_ratio=0.0,
                unified_diff="",
                status="error",
                error=str(exc),
            )

        # Step 3: re-run existing tests and partition into reacted vs silently green
        try:
            _, after = _run_pytest_verbose(work, test_args, timeout)
        except subprocess.TimeoutExpired:
            return CouplingResult(
                target=target_label,
                baseline_passed=tuple(passed1),
                tests_reacted=(),
                tests_silent=(),
                coupling_ratio=0.0,
                silent_ratio=0.0,
                unified_diff=diff_text,
                status="timeout",
                error=f"Mutated test run timed out after {timeout}s.",
            )

        reacted = tuple(sorted(t for t in passed1 if after.get(t) != "PASSED"))
        silent = tuple(sorted(t for t in passed1 if after.get(t) == "PASSED"))
        total = len(passed1)
        return CouplingResult(
            target=target_label,
            baseline_passed=tuple(passed1),
            tests_reacted=reacted,
            tests_silent=silent,
            coupling_ratio=round(len(reacted) / total, 4),
            silent_ratio=round(len(silent) / total, 4),
            unified_diff=diff_text,
            status="ok",
        )
