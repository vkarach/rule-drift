import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from .model import Fragment

Changes = dict[str, list[tuple[int, int]]]

HUNK = re.compile(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@")
DIFF = (
    "diff",
    "--unified=0",
    "--inter-hunk-context=0",
    "--find-renames",
    "--relative",
    "--text",
    "--ignore-cr-at-eol",
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)


def resolve(folder: Path, rev: str) -> str:
    run = _git(folder, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}")
    if run.returncode:
        raise RuntimeError(f"git cannot resolve {rev!r}: {run.stderr.strip() or 'unknown revision'}")
    return run.stdout.strip()


def changed_lines(folder: Path, commit: str) -> Changes:
    """Line ranges of the working tree that differ from the commit, by path under folder."""
    changes = _parse(_output(folder, *DIFF, commit, "--", "."))
    untracked = _output(folder, "ls-files", "--others", "--exclude-standard", "-z", "--", ".")
    for file in filter(None, untracked.split("\0")):
        changes[file] = [(1, sys.maxsize)]
    return changes


def touches(changes: Changes, fragments: Iterable[Fragment]) -> bool:
    return any(
        start <= f.loc.end_line and end >= f.loc.start_line
        for f in fragments
        for start, end in changes.get(f.loc.file, ())
    )


def _parse(diff: str) -> Changes:
    changes: Changes = {}
    file = None
    in_header = False
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            file, in_header = None, True
        elif in_header and line.startswith("+++ "):
            if line.startswith('+++ "'):
                raise RuntimeError(f"unsupported file name in git diff: {line[4:]}")
            file = line[4:].rstrip("\t").removeprefix("b/")
        elif hunk := HUNK.match(line):
            in_header = False
            start, count = int(hunk[1]), int(hunk[2] or 1)
            # a pure removal sits between two lines, so it covers both neighbours
            end = start + count - 1 if count else start + 1
            if file:
                changes.setdefault(file, []).append((start, end))
    return changes


def _output(folder: Path, *args: str) -> str:
    run = _git(folder, *args)
    if run.returncode:
        raise RuntimeError(f"git {args[0]} failed: {run.stderr.strip()}")
    return run.stdout


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", "-c", "core.fsmonitor=false", *args],
        cwd=folder,
        capture_output=True,
        encoding="utf-8",
        errors="surrogateescape",
    )
