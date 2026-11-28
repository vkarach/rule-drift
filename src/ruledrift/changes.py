import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from .model import Fragment

Changes = dict[str, list[tuple[int, int]]]

GIT = ("git", "-c", "core.quotepath=false", "-c", "core.fsmonitor=false")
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


def files_at(folder: Path, commit: str, select: Callable[[Iterable[str]], list[str]]) -> list[tuple[str, bytes]]:
    blobs: dict[str, str] = {}
    for record in filter(None, _output(folder, "ls-tree", "-r", "-z", commit).split("\0")):
        meta, path = record.split("\t", 1)
        mode, _, object_id = meta.split()
        if mode in ("100644", "100755"):
            blobs[path] = object_id
    paths = select(blobs)
    return list(zip(paths, _contents(folder, [blobs[path] for path in paths]), strict=True))


def changed_lines(folder: Path, commit: str, skip: Iterable[str] = ()) -> Changes:
    # git aborts on a file it cannot open, so unreadable paths are left out
    paths = [".", *(f":(exclude,literal){path}" for path in skip)]
    changes = _parse(_output(folder, *DIFF, commit, "--", *paths))
    untracked = _output(folder, "ls-files", "--others", "--exclude-standard", "-z", "--", *paths)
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


def _contents(folder: Path, object_ids: list[str]) -> Iterator[bytes]:
    # one process for all files, starting git per file is slow on Windows
    request = "".join(f"{object_id}\n" for object_id in object_ids).encode()
    run = subprocess.run([*GIT, "cat-file", "--batch"], cwd=folder, input=request, capture_output=True)
    if run.returncode:
        raise RuntimeError(f"git cat-file failed: {run.stderr.decode(errors='replace').strip()}")
    position = 0
    for _ in object_ids:
        body = run.stdout.index(b"\n", position) + 1
        size = int(run.stdout[position:body].split()[2])
        yield run.stdout[body : body + size]
        position = body + size + 1


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*GIT, *args], cwd=folder, capture_output=True, encoding="utf-8", errors="surrogateescape")
