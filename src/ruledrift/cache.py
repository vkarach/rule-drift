import hashlib
import hmac
import json
import os
import secrets
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from . import __version__
from .config import Config
from .model import Fragment, Location

FOLDER = ".ruledrift_cache"
FILE = "fragments.json"
GRAMMARS = ("tree-sitter", "tree-sitter-javascript", "tree-sitter-python")
KEY_FILE = "cache.key"


class Cache:
    def __init__(self, project: Path, config: Config) -> None:
        self.folder = project / FOLDER
        self.fingerprint = _fingerprint(config)
        self.key = _key()
        self.reused = 0
        self.parsed = 0
        self._stored = self._read()
        self._current: dict[str, dict] = {}

    def get(self, file: str, digest: str) -> tuple[list[Fragment], bool, list[str]] | None:
        entry = self._stored.get(file)
        intact = (
            self.key is not None
            and isinstance(entry, dict)
            and isinstance(entry.get("checksum"), str)
            and hmac.compare_digest(entry["checksum"], _checksum(entry, self.key))
        )
        if not intact or entry["sha256"] != digest:
            self.parsed += 1
            return None
        self.reused += 1
        return [_fragment(data) for data in entry["fragments"]], entry["error"], entry["notes"]

    def put(self, file: str, digest: str, fragments: list[Fragment], error: bool, notes: list[str]) -> None:
        entry = {"sha256": digest, "error": error, "notes": notes, "fragments": [asdict(f) for f in fragments]}
        if self.key is not None:
            self._current[file] = {**entry, "checksum": _checksum(entry, self.key)}

    def save(self) -> None:
        self.folder.mkdir(exist_ok=True)
        (self.folder / ".gitignore").write_text("*\n", encoding="utf-8", newline="\n")
        temporary = self.folder / f"{FILE}.{os.getpid()}.tmp"
        content = {"fingerprint": self.fingerprint, "files": self._current}
        temporary.write_text(json.dumps(content, sort_keys=True), encoding="utf-8")
        temporary.replace(self.folder / FILE)

    def _read(self) -> dict:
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


def _checksum(entry: dict, key: bytes) -> str:
    # keyed, so a cache file committed to the checked project cannot pass for one this machine wrote
    body = {name: value for name, value in entry.items() if name != "checksum"}
    return hmac.new(key, json.dumps(body, sort_keys=True).encode(), hashlib.sha256).hexdigest()


def key_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    return Path(base or Path.home() / ".cache") / "ruledrift"


def _key() -> bytes | None:
    """A per-user secret kept outside every checked project; None disables reuse."""
    path = key_folder() / KEY_FILE
    try:
        key = path.read_bytes()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{KEY_FILE}.{os.getpid()}.tmp")
        temporary.write_bytes(secrets.token_bytes(32))
        temporary.replace(path)
        return path.read_bytes()
    except OSError:
        return None


def _fragment(data: dict) -> Fragment:
    fields = {key: _tuples(value) for key, value in data.items() if key != "loc"}
    return Fragment(loc=Location(**data["loc"]), **fields)


def _tuples(value):
    return tuple(map(_tuples, value)) if isinstance(value, list) else value
