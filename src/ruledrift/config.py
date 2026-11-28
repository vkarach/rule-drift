import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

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
    return parse(path, path.read_text(encoding="utf-8"))


def parse(path: Path | str, text: str) -> Config:
    """Settings from the text of a ruledrift.toml; `path` only names it in error messages."""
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
