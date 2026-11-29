from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from .. import adapters
from ..model import Experiment, Finding, Fragment, PathResult
from ..parsing import EXTENSIONS, parse
from ..source import project_dir
from .patcher import PatchError, patch_files
from .sandbox import RunResult, run, temporary_copy
from .spec import SPEC_NAME, Spec, load

NOT_RUN = f"{SPEC_NAME} not found, the experiment was not run"


class _Stop(Exception):
    pass


def run_experiment(root: Path, findings: Sequence[Finding], passed: Sequence[str] = ()) -> Experiment:
    folder = project_dir(root)
    spec = load(folder)
    if spec is None:
        return Experiment(error=NOT_RUN)
    started = Experiment(target=f"{spec.file}:{spec.symbol}", attribute=spec.attribute)
    try:
        with temporary_copy(folder) as copy:
            return _steps(copy, spec, findings, started, passed)
    except (_Stop, PatchError) as exc:
        return replace(started, error=str(exc))
    except OSError:  # the message would contain the random folder name
        return replace(started, error="could not prepare the temporary copy of the project")


def _steps(
    copy: Path, spec: Spec, findings: Sequence[Finding], result: Experiment, passed: Sequence[str],
) -> Experiment:
    target = _target(copy, spec)
    group = next((f.locations for f in findings if any(_same(target, c) for c in f.locations)), (target,))
    sources = {c.loc.file: _read(copy, c.loc.file) for c in group}
    one = patch_files(sources, [target], spec.attribute)
    every = patch_files(sources, group, spec.attribute)
    _check_syntax({c.loc.file: c.language for c in group}, sources, one.patched_files, every.patched_files)

    def tests() -> RunResult:
        return run(spec.test_command, copy, spec.timeout, passed)

    def probes(names: Sequence[str]) -> dict[str, RunResult]:
        return {name: run(command, copy, spec.timeout, passed) for name, command in spec.probes if name in names}

    for _ in range(2):
        existing = tests()
        if existing.status != "PASS":
            outcome = existing.reason or existing.status
            raise _Stop(f"existing tests did not pass twice before the change: {outcome}")
    before = probes([name for name, _ in spec.probes])
    # a probe has to fail on the old rule, or its later result means nothing
    valid = [name for name, outcome in before.items() if outcome.status == "FAIL"]
    _write(copy, one.patched_files)
    after_one = probes(valid)
    _write(copy, every.patched_files)
    after_all = probes(valid)
    return replace(
        result,
        edits_required=len({(c.loc.file, c.span) for c in group}),
        paths=tuple(_path_result(name, before[name], after_one.get(name), after_all.get(name)) for name in before),
        tests_after=tests().status,
        diff_one=one.unified_diff,
        diff_all=every.unified_diff,
    )


def _path_result(name: str, before: RunResult, one: RunResult | None, every: RunResult | None) -> PathResult:
    if one is None or every is None:
        outcome = "passed" if before.status == "PASS" else before.reason
        return PathResult(name, "error", "error", f"before the change: {outcome}")
    notes = [f"after {when}: {r.reason}" for when, r in (("one edit", one), ("all edits", every)) if r.reason]
    return PathResult(name, one.status, every.status, "; ".join(notes))


def _target(copy: Path, spec: Spec) -> Fragment:
    language = EXTENSIONS.get(Path(spec.file).suffix)
    if language is None or not (copy / spec.file).is_file():
        raise _Stop(f"target file not found or not supported: {spec.file}")
    source = (copy / spec.file).read_bytes()
    fragments = adapters.extract(language, spec.file, parse(language, source), source)
    matches = [fragment for fragment in fragments if fragment.symbol == spec.symbol]
    where = f"{spec.file}:{spec.symbol}"
    if spec.line is not None:
        matches = [f for f in matches if source.count(b"\n", 0, f.span[0]) + 1 == spec.line]
        where += f":{spec.line}"
    if not matches:
        raise _Stop(f"no condition found in {where}")
    if len(matches) > 1:
        raise _Stop(f"{len(matches)} conditions found in {where}, expected 1")
    return matches[0]


def _same(a: Fragment, b: Fragment) -> bool:
    return (a.loc.file, a.span) == (b.loc.file, b.span)


def _read(copy: Path, file: str) -> str:
    # bytes keep line endings, which the patcher spans depend on
    try:
        return (copy / file).read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise _Stop(f"file is not UTF-8: {file}") from None


def _check_syntax(languages: dict[str, str], sources: dict[str, str], *patched: dict[str, str]) -> None:
    def broken(file: str, text: str) -> bool:
        return parse(languages[file], text.encode("utf-8")).root_node.has_error

    for files in patched:
        for file, text in files.items():
            if broken(file, text) and not broken(file, sources[file]):
                raise _Stop(f"the patched {file} does not parse")


def _write(copy: Path, files: dict[str, str]) -> None:
    for file, text in files.items():
        (copy / file).write_bytes(text.encode("utf-8"))
