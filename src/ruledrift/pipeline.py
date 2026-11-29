import errno
import hashlib
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from . import __version__, adapters, changes, detect, hints, risk
from .adapters._syntax import CRITICAL
from .cache import Cache
from .config import Config
from .model import Finding, Fragment, Report
from .normalize import count_terms, has_domain_anchor, normalize, render_tree
from .parsing import EXTENSIONS, has_syntax_error, parse
from .source import OnError, discover, project_dir, select


def run(
    root: Path,
    config: Config,
    base: str | None = None,
    cache: Cache | None = None,
    on_unreadable: OnError = lambda path, exc: None,
    headlines: Sequence[str] = (),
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

    notes: list[str] = []
    files = 0
    files_read = 0
    for rel, path in discover(root, config.include, config.exclude, cannot_read):
        files += 1
        try:
            source = path.read_bytes()
        except OSError as exc:
            cannot_read(rel, exc)
            continue
        if _is_wide(source):  # parsed as bytes it yields nothing and would pass
            cannot_read(rel, OSError(errno.EILSEQ, "file is UTF-16 or UTF-32, save it as UTF-8"))
            continue
        files_read += 1
        content = hashlib.sha256(source)
        digest.update(rel.encode() + b"\0" + content.digest())
        cached = cache.get(rel, content.hexdigest()) if cache else None
        found, error, limitations = cached or _extract(EXTENSIONS[path.suffix], rel, source)
        notes.extend(limitations)
        if cache:
            cache.put(rel, content.hexdigest(), found, error, limitations)
        fragments += found
        if error:
            skipped.append(rel)
    if not files and not unreadable:  # nothing was checked, so this must not look like a pass
        raise ValueError(f"no Python or JavaScript files found in {root}")
    base_rules = _base_fragments(root, config, commit, unreadable) if commit else []
    prior = _previous_forms(base_rules, fragments, config.min_terms) if base_rules else {}
    coverage = {"files_read": files_read, "extracted": len(fragments), "eligible": 0}
    findings = detect.detect(fragments, config.min_terms, ignored_ids=frozenset(config.ignore),
                             previous=prior, coverage=coverage, notes=notes)
    critical = sorted({note.removeprefix(CRITICAL) for note in notes if note.startswith(CRITICAL)})
    notes = [note for note in notes if not note.startswith(CRITICAL)]
    if commit:
        changed = changes.changed_lines(folder, commit, skip=unreadable)
        findings = _against_base(findings, changed, base_rules)
    return Report(
        tool_version=__version__,
        config_hash=config.digest(),
        input_hash=digest.hexdigest(),
        risk=risk.overall(findings, introduced_only=bool(commit)),
        findings=findings,
        skipped=skipped,
        unreadable=sorted(unreadable),
        base=commit,
        analysis_notes=[*headlines, *sorted(set(notes))],
        coverage=coverage,
        critical=critical,
    )


def _is_wide(source: bytes) -> bool:
    # without a byte order mark, only the high share of NUL bytes tells UTF-16 and UTF-32 apart from UTF-8
    marks = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")
    return source.startswith(marks) or source.count(0) * 5 > len(source)


def _extract(language: str, file: str, source: bytes) -> tuple[list[Fragment], bool, list[str]]:
    tree = parse(language, source)
    notes: list[str] = []
    try:
        found = adapters.extract(language, file, tree, source, notes=notes)
    except RecursionError:
        return [], True, [f"{CRITICAL}{file}: nested too deeply, the file was not analysed"]
    return found, has_syntax_error(language, tree), notes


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


def _previous_forms(base: list[Fragment], current: list[Fragment], min_terms: int) -> dict[Fragment, str]:
    """Follow unambiguous sites across revisions, including when line numbers moved."""
    def sites(fragments):
        grouped = defaultdict(list)
        for f in fragments:
            if f.symbol:
                grouped[(f.language, f.loc.file, f.symbol, f.decision)].append(f)
        return grouped

    before, after = sites(base), sites(current)
    prior = {}
    for site in sorted(before.keys() & after.keys()):
        old = before[site]
        new = after[site]
        if len(old) != len(new):
            continue
        old_by_form, new_by_form = defaultdict(list), defaultdict(list)
        for f in old:
            old_by_form[_form(f)].append(f)
        for f in new:
            new_by_form[_form(f)].append(f)
        matches = []
        for key in sorted(old_by_form.keys() & new_by_form.keys()):
            if len(old_by_form[key]) == len(new_by_form[key]):
                # All these occurrences had the same form. Their internal order is immaterial.
                matches.extend(zip(old_by_form.pop(key), new_by_form.pop(key)))
        remaining_old = [f for group in old_by_form.values() for f in group]
        remaining_new = [f for group in new_by_form.values() for f in group]
        if len(remaining_old) == len(remaining_new) == 1:
            matches.append((remaining_old[0], remaining_new[0]))
        for original, current_site in matches:
            tree = normalize(original)
            if count_terms(tree) >= min_terms and has_domain_anchor(tree):
                prior[current_site] = render_tree(tree)
    return prior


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
                # a finding judged LOW (shape checks) stays non-blocking as a new copy too
                finding = replace(finding, rule=rule, risk="LOW" if finding.risk == "LOW" else risk.for_rule(rule))
            hint = hints.build_hint(rule, list(finding.locations), finding.difference, touched)
            finding = replace(finding, hint=hint, introduced_by_patch=True)
        result.append(finding)
    return result


def _form(fragment: Fragment) -> str:
    return render_tree(normalize(fragment))
