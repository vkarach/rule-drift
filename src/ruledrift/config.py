import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_EXCLUDE = ("node_modules", ".venv", "venv", ".git", "build", "dist", ".ruledrift_cache", "ruledrift-out")


@dataclass(frozen=True)
class Config:
    exclude: tuple[str, ...] = DEFAULT_EXCLUDE
    min_terms: int = 2
    fail_on: str = "MEDIUM"
    ignore: tuple[str, ...] = field(default_factory=tuple)

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


def load(path: Path | None) -> Config:
    if path is None or not path.exists():
        return Config()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return Config(
        exclude=tuple(data.get("exclude", DEFAULT_EXCLUDE)),
        min_terms=int(data.get("min_terms", 2)),
        fail_on=str(data.get("fail_on", "MEDIUM")),
        ignore=tuple(data.get("ignore", ())),
    )
