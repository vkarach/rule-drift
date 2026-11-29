import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

from . import changes
from .model import RISK_ORDER
from .source import project_dir

CONFIG_NAME = "ruledrift.toml"
DEFAULT_EXCLUDE = (
    "node_modules/",
    ".venv/",
    "venv/",
    ".git/",
    "__pycache__/",
    "build/",
    "dist/",
    ".ruledrift_cache/",
    "ruledrift-out/",
)


@dataclass(frozen=True)
class Config:
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = DEFAULT_EXCLUDE
    min_terms: int = 2
    fail_on: str = "MEDIUM"
    ignore: tuple[str, ...] = ()

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


def load(root: Path, explicit: Path | None = None) -> Config:
    path = explicit or project_dir(root) / CONFIG_NAME
    if explicit is None and not path.is_file():
        return Config()
    return parse(path.read_text(encoding="utf-8"), path)


def for_check(root: Path, explicit: Path | None = None, base: str | None = None) -> tuple[Config, list[str]]:
    if explicit or not base:
        return load(root, explicit), []
    # a patch must not choose the settings it is judged by
    folder = project_dir(root)
    commit = changes.resolve(folder, base)
    found = changes.files_at(folder, commit, lambda paths: [p for p in paths if p == CONFIG_NAME])
    before = found[0][1] if found else None
    current = folder / CONFIG_NAME
    after = current.read_bytes() if current.is_file() else None
    config = Config() if before is None else parse(before.decode("utf-8"), f"{base}:{CONFIG_NAME}")
    if _lines(before) == _lines(after):
        return config, []
    return config, [f"{CONFIG_NAME} differs from the base revision, so the base settings are used"]


def _lines(content: bytes | None) -> list[bytes] | None:
    return None if content is None else content.splitlines()


def parse(text: str, path: Path | str) -> Config:
    data = tomllib.loads(text)
    unknown = sorted(set(data) - set(Config.__dataclass_fields__))
    if unknown:
        raise ValueError(f"{path}: unknown settings: {', '.join(unknown)}")
    return Config(
        include=_strings(path, data, "include"),
        exclude=DEFAULT_EXCLUDE + _strings(path, data, "exclude"),
        min_terms=_min_terms(path, data),
        fail_on=_fail_on(path, data),
        ignore=_strings(path, data, "ignore"),
    )


def _strings(path: Path, data: dict, key: str) -> tuple[str, ...]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{path}: {key} must be a list of strings")
    return tuple(value)


def _min_terms(path: Path, data: dict) -> int:
    value = data.get("min_terms", Config.min_terms)
    if type(value) is not int or value < 1:
        raise ValueError(f"{path}: min_terms must be a positive integer, got {value!r}")
    return value


def _fail_on(path: Path, data: dict) -> str:
    value = data.get("fail_on", Config.fail_on)
    if value not in tuple(RISK_ORDER):
        raise ValueError(f"{path}: fail_on must be one of {', '.join(RISK_ORDER)}, got {value!r}")
    return value
