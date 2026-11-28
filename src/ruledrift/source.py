from collections.abc import Iterator
from pathlib import Path

from pathspec import GitIgnoreSpec

from .parsing import EXTENSIONS

VENV_MARKER = "pyvenv.cfg"


def project_dir(root: Path) -> Path:
    return root.parent if root.is_file() else root


def discover(root: Path, include: tuple[str, ...], exclude: tuple[str, ...]) -> list[tuple[str, Path]]:
    """Source files under root, sorted for a stable order."""
    if root.is_file():
        if root.suffix not in EXTENSIONS:
            raise ValueError(f"unsupported file type: {root.name}")
        return [(root.name, root)]
    # sort by the posix string: Path ordering ignores case on Windows only
    return sorted(_walk(root, GitIgnoreSpec.from_lines(include), GitIgnoreSpec.from_lines(exclude)))


def _walk(root: Path, include: GitIgnoreSpec, exclude: GitIgnoreSpec) -> Iterator[tuple[str, Path]]:
    for folder, subfolders, files in root.walk():
        subfolders[:] = [
            name
            for name in subfolders
            if not exclude.match_file((folder / name).relative_to(root).as_posix() + "/")
            and not (folder / name / VENV_MARKER).is_file()
        ]
        for name in files:
            path = folder / name
            rel = path.relative_to(root).as_posix()
            if path.suffix not in EXTENSIONS or exclude.match_file(rel):
                continue
            if include.patterns and not include.match_file(rel):
                continue
            yield rel, path
