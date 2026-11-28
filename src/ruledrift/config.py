import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .model import RISK_ORDER

CONFIG_NAME = "ruledrift.toml"
DEFAULT_EXCLUDE = ("node_modules", ".venv", "venv", ".git", "build", "dist", ".ruledrift_cache", "ruledrift-out")


@dataclass(frozen=True)
class Config:
    exclude: tuple[str, ...] = DEFAULT_EXCLUDE
    min_terms: int = 2
    fail_on: str = "MEDIUM"
    ignore: tuple[str, ...] = field(default_factory=tuple)

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


def load(root: Path, explicit: Path | None = None) -> Config:
    path = explicit or root / CONFIG_NAME
    if explicit is None and not path.is_file():
        return Config()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    fail_on = data.get("fail_on", "MEDIUM")
    if fail_on not in tuple(RISK_ORDER):
        raise ValueError(f"{path}: fail_on must be one of {', '.join(RISK_ORDER)}, got {fail_on!r}")
    return Config(
        exclude=tuple(data.get("exclude", DEFAULT_EXCLUDE)),
        min_terms=int(data.get("min_terms", 2)),
        fail_on=fail_on,
        ignore=tuple(data.get("ignore", ())),
    )
