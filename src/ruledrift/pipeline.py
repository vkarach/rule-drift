import hashlib
from collections import Counter
from dataclasses import replace
from pathlib import Path

from . import __version__, adapters, changes, detect, hints, risk
from .cache import Cache
from .config import Config
from .model import Finding, Fragment, Report
from .normalize import normalize, render_tree
from .parsing import EXTENSIONS, has_syntax_error, parse
from .source import OnError, discover, project_dir, select


def run(
    root: Path,
    config: Config,
    base: str | None = None,
    cache: Cache | None = None,
    on_unreadable: OnError = lambda path, exc: None,
) -> Report:
    folder = project_dir(root)
    commit = changes.resolve(folder, base) if base else ""
    digest = hashlib.sha256()
    fragments: list[Fragment] = []
    skipped: list[str] = []
    unreadable: list[str] = []

    def cannot_read(rel: str, exc: OSError) -> None:
        unreadable.append(rel)
        on_unreadable(rel, exc)

    files = 0
    for rel, path in discover(root, config.include, config.exclude, cannot_read):
        files += 1
        try:
            source = path.read_bytes()
        except OSError as exc:
            cannot_read(rel, exc)
            continue
        content = hashlib.sha256(source)
        digest.update(rel.encode() + b"\0" + content.digest())
        cached = cache.get(rel, content.hexdigest()) if cache else None
        found, error = cached or _extract(EXTENSIONS[path.suffix], rel, source)
        if cache:
            cache.put(rel, content.hexdigest(), found, error)
        fragments += found
        if error:
            skipped.append(rel)
    if not files and not unreadable:  # nothing was checked, so this must not look like a pass
        raise ValueError(f"no Python or JavaScript files found in {root}")
    findings = detect.detect(fragments, config.min_terms, ignored_ids=frozenset(config.ignore))
    if commit:
        changed = changes.changed_lines(folder, commit, skip=unreadable)
        findings = _against_base(findings, changed, _base_fragments(root, config, commit, unreadable))
    return Report(
        tool_version=__version__,
        config_hash=config.digest(),
        input_hash=digest.hexdigest(),
        risk=risk.overall(findings, introduced_only=bool(commit)),
        findings=findings,
        skipped=skipped,
        unreadable=sorted(unreadable),
        base=commit,
    )


def _extract(language: str, file: str, source: bytes) -> tuple[list[Fragment], bool]:
    tree = parse(language, source)
    return adapters.extract(language, file, tree, source), has_syntax_error(language, tree)


def _base_fragments(root: Path, config: Config, commit: str, unreadable: list[str]) -> list[Fragment]:
    def scanned(paths):
        if root.is_file():
            wanted = [path for path in paths if path == root.name]
        else:
            wanted = select(paths, config.include, config.exclude)
        # both sides must cover the same files, or copy counts cannot be compared
        return [path for path in wanted if not any(_within(path, skipped) for skipped in unreadable)]

    files = changes.files_at(project_dir(root), commit, scanned)
    return [f for rel, source in files for f in _extract(EXTENSIONS[Path(rel).suffix], rel, source)[0]]


def _within(path: str, skipped: str) -> bool:
    return path == skipped or (skipped.endswith("/") and path.startswith(skipped))


def _against_base(findings: list[Finding], changed: changes.Changes, base: list[Fragment]) -> list[Finding]:
    existing = Counter(form for form, *_ in {(_form(f), f.loc, f.span) for f in base})
    result = []
    for finding in findings:
        touched = [changes.touches(changed, [f]) for f in finding.locations]
        if any(touched):
            rule = finding.rule
            # more copies of a rule the base already had, drift keeps its higher rule
            if rule == "RD001" and 0 < existing[_form(finding.locations[0])] < finding.edits_required:
                rule = "RD003"
                finding = replace(finding, rule=rule, risk=risk.for_rule(rule))
            hint = hints.build_hint(rule, list(finding.locations), finding.difference, touched)
            finding = replace(finding, hint=hint, introduced_by_patch=True)
        result.append(finding)
    return result


def _form(fragment: Fragment) -> str:
    return render_tree(normalize(fragment))
