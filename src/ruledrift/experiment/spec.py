import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

SPEC_NAME = "experiment.toml"
DEFAULT_TIMEOUT = 60
SETTINGS = {"attribute", "test_command", "timeout", "target", "probes"}


@dataclass(frozen=True)
class Spec:
    file: str  # relative to the project, forward slashes
    symbol: str
    attribute: str
    test_command: str
    probes: tuple[tuple[str, str], ...]  # (path name, command) in file order
    timeout: float
    line: int | None = None


def load(folder: Path) -> Spec | None:
    path = folder / SPEC_NAME
    if not path.is_file():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    unknown = sorted(set(data) - SETTINGS)
    if unknown:
        raise ValueError(f"{path}: unknown settings: {', '.join(unknown)}")
    target = _table(path, data, "target")
    probes = _table(path, data, "probes")
    if not probes:
        raise ValueError(f"{path}: probes must name at least one path")
    timeout = data.get("timeout", DEFAULT_TIMEOUT)
    if type(timeout) not in (int, float) or not timeout > 0:
        raise ValueError(f"{path}: timeout must be a positive number, got {timeout!r}")
    line = target.get("line")
    if line is not None and (type(line) is not int or line < 1):
        raise ValueError(f"{path}: target.line must be a positive integer")
    return Spec(
        file=_inside(path, _text(path, target, "file", "target.")),
        symbol=_text(path, target, "symbol", "target."),
        attribute=_text(path, data, "attribute"),
        test_command=_text(path, data, "test_command"),
        probes=tuple((name, _text(path, probes, name, "probes.")) for name in probes),
        timeout=timeout,
        line=line,
    )


def _table(path: Path, data: dict, key: str) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ValueError(f"{path}: {key} must be a table")
    return value


def _text(path: Path, data: dict, key: str, prefix: str = "") -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path}: {prefix}{key} must be a non-empty string")
    return value


def _inside(path: Path, file: str) -> str:
    # the patcher writes this file in the copy, so it must not point anywhere else
    posix = PurePosixPath(file)
    if posix.is_absolute() or PureWindowsPath(file).anchor or ".." in PureWindowsPath(file).parts:
        raise ValueError(f"{path}: target.file must stay inside the project, got {file!r}")
    return posix.as_posix()
