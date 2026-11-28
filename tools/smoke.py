"""Run RuleDrift on every example and on odd inputs, and compare with the expected verdicts.

usage: uv run python tools/smoke.py      (exit 0 = everything as expected)

Odd inputs (empty folder, syntax error, unreadable file, bad config, git with --base, ...)
are created in a temporary folder, so nothing in the repository changes.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"
COPY = "def portal(o):\n    return o.ready and not o.hold\n\n\ndef api(o):\n    return o.ready and not o.hold\n"


def ruledrift(*args: str, out: Path) -> tuple[int, str]:
    run = subprocess.run([sys.executable, "-m", "ruledrift", *args, "--out", str(out)],
                         capture_output=True, encoding="utf-8", env={**os.environ, "NO_COLOR": "1"})
    return run.returncode, run.stdout + run.stderr


def write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


def git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=smoke", "-c", "user.email=smoke@example.com", *args],
                   cwd=folder, check=True, capture_output=True)


def odd_inputs(tmp: Path) -> list[tuple[str, list[str], int, str]]:
    """(name, arguments, expected exit code, text the output must contain)"""
    (tmp / "empty").mkdir()
    write(tmp / "text_only" / "notes.txt", "hi\n")
    write(tmp / "syntax" / "a.py", COPY + "\ndef broken(:\n")
    write(tmp / "latin1" / "a.py", b"# caf\xe9\n" + COPY.encode())
    write(tmp / "bad_config" / "a.py", COPY)
    write(tmp / "bad_config" / "ruledrift.toml", "foo = 1\n")
    write(tmp / "fail_on_high" / "a.py", COPY)
    write(tmp / "fail_on_high" / "ruledrift.toml", 'fail_on = "HIGH"\n')
    write(tmp / "unreadable" / "a.py", COPY)
    secret = write(tmp / "unreadable" / "b.py", COPY)
    secret.chmod(0)

    repo = tmp / "git_patch"
    write(repo / "dispatch.py", "def can_dispatch(o):\n    return o.ready and not o.hold\n")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    write(repo / "batch.py", "def batch(o):\n    return o.ready and not o.hold\n")  # the patch adds a copy

    cases = [
        ("empty folder", ["check", str(tmp / "empty")], 2, "NOT CHECKED — no Python or JavaScript files"),
        ("only a .txt file", ["check", str(tmp / "text_only")], 2, "NOT CHECKED"),
        ("a single .txt file", ["check", str(tmp / "text_only" / "notes.txt")], 2, "unsupported file type"),
        ("a single .py file", ["check", str(EX / "patch_b" / "dispatch.py")], 1, "BLOCKED"),
        ("syntax error in a file", ["check", str(tmp / "syntax")], 1, "Partially parsed (syntax errors): a.py"),
        ("file not in UTF-8", ["check", str(tmp / "latin1")], 1, "Same condition copied in 2 places"),
        ("unknown config setting", ["check", str(tmp / "bad_config")], 2, "unknown settings: foo"),
        ("fail_on = HIGH, MEDIUM problem", ["check", str(tmp / "fail_on_high")], 0, "below the HIGH limit"),
        ("path does not exist", ["check", str(tmp / "nope")], 2, "path does not exist"),
        ("unknown --base revision", ["check", str(repo), "--base", "nope"], 2, "cannot resolve 'nope'"),
        ("--base HEAD, patch adds a copy", ["check", str(repo), "--base", "HEAD"], 1, "RD003"),
        ("compare with a missing side", ["compare", str(EX / "patch_a"), str(tmp / "nope")], 2, "NOT CHECKED"),
    ]
    if os.access(secret, os.R_OK):  # root reads everything
        print("note: running as root, the unreadable file case is skipped")
    else:
        cases.append(("unreadable file", ["check", str(tmp / "unreadable")], 2, "INCOMPLETE CHECK"))
    return cases


def examples() -> list[tuple[str, list[str], int, str]]:
    def check(name: str, code: int, text: str, *extra: str):
        return (f"examples/{name} {' '.join(extra)}".strip(), ["check", str(EX / name), *extra], code, text)

    return [
        check("patch_a", 0, "PASSED"),
        check("patch_b", 1, "Same condition copied in 3 places"),
        check("drift", 1, "missing term: label"),
        check("patch_a_js", 0, "PASSED"),
        check("patch_b_js", 1, "Same condition copied in 3 places"),
        check("drift_js", 1, "RD002"),
        check("registration", 1, "RD001"),
        check("telecom_roaming/patch_a", 0, "PASSED"),
        check("telecom_roaming/patch_b", 1, "RD002"),
        check("telecom_roaming/patch_b", 1, "misses 2 paths (api, batch)", "--experiment"),
        check("patch_b", 1, "RULEDRIFT BLOCKED", "--format", "agent"),
        check("patch_b", 1, "reproducible: report.json sha256", "--verify-repro"),
        ("compare patch_a patch_b", ["compare", str(EX / "patch_a"), str(EX / "patch_b")], 0,
         "patch_a is easier to change"),
        # one example per supported code form
        check("guard_copies", 1, "Same condition copied in 3 places"),
        check("de_morgan", 1, "Same condition copied in 3 places"),
        check("boundary_drift", 1, "comparison differs: age > 18"),
        check("boundary_drift_js", 1, "comparison differs: age > 18"),
        check("guard_drift_js", 1, "missing term: inStock"),
        check("comprehension_copies", 1, "(filter)"),
        check("action_branches", 1, "missing term: !cancelled"),
        check("dict_fields", 1, 'field "delete"'),
        check("ternary_copies", 1, "(conditional choice)"),
        check("null_checks", 1, "is not None"),
        check("class_methods", 1, "RD001"),
        check("multi_file_drift", 1, "missing term: kyc_verified"),
        check("mixed_languages", 1, "Same condition copied in 2 places"),
        check("switch_copies_js", 1, "RD001"),
    ] + [
        check(f"clean/{folder.name}", 0, "PASSED")
        for folder in sorted((EX / "clean").iterdir()) if folder.is_dir()
    ]


# Known analysis gaps: the expected result above is the correct one, the tool does not reach it yet.
KNOWN_ISSUES = {
    "examples/clean/numeric_ranges": "false positive: disjoint numeric ranges",
    "examples/clean/numeric_ranges_js": "false positive: disjoint numeric ranges",
    "examples/clean/complementary_rules": "false positive: a condition and its negation",
    "examples/switch_copies_js": "missed: a guard inside a switch case vs a flat copy",
}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        cases = examples() + odd_inputs(tmp)
        failed = known = 0
        width = max(len(c[0]) for c in cases)
        for title, args, code, text in cases:
            if args[0] == "check" and "--experiment" not in args and "--verify-repro" not in args:
                args = [*args, "--no-cache"]
            got, output = ruledrift(*args, out=tmp / "out")
            ok = got == code and text in output
            first = output.strip().splitlines()[0] if output.strip() else ""
            issue = KNOWN_ISSUES.get(title)
            if issue and not ok:
                known += 1
                print(f"~ {title.ljust(width)}  exit {got} (want {code})  known issue, {issue}")
                continue
            failed += not ok
            fixed = "  (known issue fixed: remove it from KNOWN_ISSUES)" if issue else ""
            print(f"{'✓' if ok else '✗'} {title.ljust(width)}  exit {got} (want {code})  {first[:70]}{fixed}")
            if not ok:
                print(f"    expected to see: {text}\n" + "".join(f"    | {line}\n" for line in output.splitlines()[:8]))
        (tmp / "unreadable" / "b.py").chmod(0o644)  # so the temporary folder can be removed
    print(f"\n{len(cases) - failed - known} of {len(cases)} as expected, {known} known issues")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
