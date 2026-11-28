from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath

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


def select(paths: Iterable[str], include: tuple[str, ...], exclude: tuple[str, ...]) -> list[str]:
    # same rules as discover, for a listing that is not on disk
    paths = sorted(paths)
    included, excluded = GitIgnoreSpec.from_lines(include), GitIgnoreSpec.from_lines(exclude)
    venvs = {path.rpartition("/")[0] for path in paths if path.endswith("/" + VENV_MARKER)}

    def pruned(folder: str) -> bool:
        return folder in venvs or excluded.match_file(folder + "/")

    return [
        path
        for path in paths
        if _wanted(path, included, excluded)
        and not any(pruned(folder.as_posix()) for folder in PurePosixPath(path).parents[:-1])
    ]


def _wanted(rel: str, include: GitIgnoreSpec, exclude: GitIgnoreSpec) -> bool:
    if PurePosixPath(rel).suffix not in EXTENSIONS or exclude.match_file(rel):
        return False
    return not include.patterns or include.match_file(rel)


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
            if _wanted(rel, include, exclude):
                yield rel, path
