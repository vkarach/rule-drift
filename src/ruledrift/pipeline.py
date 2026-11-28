import hashlib
from dataclasses import replace
from pathlib import Path

from . import __version__, adapters, changes, detect, risk
from .config import Config
from .model import Fragment, Report
from .parsing import EXTENSIONS, parse
from .source import discover


def run(root: Path, config: Config, base: str | None = None) -> Report:
    folder = root.parent if root.is_file() else root
    commit = changes.resolve(folder, base) if base else ""
    digest = hashlib.sha256()
    fragments: list[Fragment] = []
    skipped: list[str] = []
    for rel, path in discover(root, config.include, config.exclude):
        source = path.read_bytes()
        digest.update(rel.encode() + b"\0" + hashlib.sha256(source).digest())
        language = EXTENSIONS[path.suffix]
        tree = parse(language, source)
        if tree.root_node.has_error:
            skipped.append(rel)
        fragments += adapters.extract(language, rel, tree, source)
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
