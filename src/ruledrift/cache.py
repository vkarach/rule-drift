import hashlib
import json
import os
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from . import __version__
from .config import Config
from .model import Fragment, Location

FILE = "fragments.json"
GRAMMARS = ("tree-sitter", "tree-sitter-javascript", "tree-sitter-python")


def folder_for(project: Path) -> Path:
    base = os.environ.get("RULEDRIFT_CACHE_DIR")
    if not base:
        shared = os.environ.get("LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME", "")
        base = Path(shared if os.path.isabs(shared) else Path.home() / ".cache") / "ruledrift"
    key = hashlib.sha256(str(project.resolve()).encode("utf-8", "surrogateescape")).hexdigest()
    return Path(base) / key[:16]


class Cache:
    def __init__(self, project: Path, config: Config) -> None:
        self.folder = folder_for(project)
        # whoever writes the checked code must not be able to write the cache
        self.trusted = not self.folder.resolve().is_relative_to(project.resolve())
        self.fingerprint = _fingerprint(config)
        self.reused = 0
        self.parsed = 0
        self._stored = self._read()
        self._current: dict[str, dict] = {}

    def get(self, file: str, digest: str) -> tuple[list[Fragment], bool, list[str]] | None:
        entry = self._stored.get(file)
        intact = isinstance(entry, dict) and entry.get("checksum") == _checksum(entry)
        if not intact or entry["sha256"] != digest:
            self.parsed += 1
            return None
        self.reused += 1
        return [_fragment(data) for data in entry["fragments"]], entry["error"], entry["notes"]

    def put(self, file: str, digest: str, fragments: list[Fragment], error: bool, notes: list[str]) -> None:
        entry = {"sha256": digest, "error": error, "notes": notes, "fragments": [asdict(f) for f in fragments]}
        self._current[file] = {**entry, "checksum": _checksum(entry)}

    def save(self) -> None:
        if not self.trusted:
            raise OSError(f"{self.folder} is inside the checked folder")
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / f"{FILE}.{os.getpid()}.tmp"
        content = {"fingerprint": self.fingerprint, "files": self._current}
        temporary.write_text(json.dumps(content, sort_keys=True), encoding="utf-8")
        temporary.replace(self.folder / FILE)

    def _read(self) -> dict:
        if not self.trusted:
            return {}
        try:
            data = json.loads((self.folder / FILE).read_bytes())
            if data["fingerprint"] == self.fingerprint and isinstance(data["files"], dict):
                return data["files"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            pass
        return {}


def _fingerprint(config: Config) -> str:
    parts = [__version__, _grammar_versions(), _code_hash(), config.digest()]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _grammar_versions() -> str:
    return " ".join(f"{name} {version(name)}" for name in GRAMMARS)


def _code_hash() -> str:
    # the version number alone does not change while adapters are being edited
    package = Path(__file__).parent
    digest = hashlib.sha256()
    for name in sorted(path.relative_to(package).as_posix() for path in package.rglob("*.py")):
        digest.update(name.encode() + b"\0" + hashlib.sha256((package / name).read_bytes()).digest())
    return digest.hexdigest()


def _checksum(entry: dict) -> str:
    body = {key: value for key, value in entry.items() if key != "checksum"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _fragment(data: dict) -> Fragment:
    fields = {key: _tuples(value) for key, value in data.items() if key != "loc"}
    return Fragment(loc=Location(**data["loc"]), **fields)


def _tuples(value):
    return tuple(map(_tuples, value)) if isinstance(value, list) else value
