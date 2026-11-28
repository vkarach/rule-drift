import hashlib
from dataclasses import replace
from pathlib import Path

from . import __version__, adapters, changes, detect, risk
from .cache import Cache
from .config import Config
from .model import Fragment, Report
from .parsing import EXTENSIONS, parse
from .source import discover, project_dir


def run(root: Path, config: Config, base: str | None = None, cache: Cache | None = None) -> Report:
    folder = project_dir(root)
    commit = changes.resolve(folder, base) if base else ""
    digest = hashlib.sha256()
    fragments: list[Fragment] = []
    skipped: list[str] = []
    for rel, path in discover(root, config.include, config.exclude):
        source = path.read_bytes()
        content = hashlib.sha256(source)
        digest.update(rel.encode() + b"\0" + content.digest())
        cached = cache.get(rel, content.hexdigest()) if cache else None
        found, error = cached or _extract(EXTENSIONS[path.suffix], rel, source)
        if cache:
            cache.put(rel, content.hexdigest(), found, error)
        fragments += found
        if error:
            skipped.append(rel)
    findings = detect.detect(fragments, config.min_terms)
    if commit:
        changed = changes.changed_lines(folder, commit)
        findings = [replace(f, introduced_by_patch=changes.touches(changed, f.locations)) for f in findings]
    return Report(
        tool_version=__version__,
        config_hash=config.digest(),
        input_hash=digest.hexdigest(),
        risk=risk.overall(findings, introduced_only=bool(commit)),
        findings=findings,
        skipped=skipped,
        base=commit,
    )


def _extract(language: str, file: str, source: bytes) -> tuple[list[Fragment], bool]:
    tree = parse(language, source)
    return adapters.extract(language, file, tree, source), tree.root_node.has_error
