"""The repair loop: check -> ask the model -> write the files in place -> tests + check -> repeat.

Every file is saved before its first change, so a run can always be undone. The model never
decides the verdict: `pipeline.run` and the project tests do.
"""
import dataclasses
import difflib
import json
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import pipeline
from ..config import Config
from ..parsing import EXTENSIONS
from ..report.agent_report import to_agent
from ..report.text_report import verdict
from ..model import RISK_ORDER, Finding
from . import html_diff, providers

OUT = "ruledrift-out"
BACKUP = "fix-backup.json"  # {path: original text, or null for a file the fix created}
DIFF = "fix.diff"
HTML = "fix.html"  # the same changes, readable in a browser

SYSTEM = """You fix code that a static checker blocked. The checker found copies of one business rule
that drifted apart. Do what each `fix:` line says: make the copies agree and keep the rule in ONE
shared function that every entry point calls. Keep public function names and signatures. Keep
the behaviour the tests expect. Answer ONLY with whole files, each exactly in this form:
=== FILE: relative/path.ext ===
<full file content>
=== END ===
You may add one new file for the shared function. No explanations.

Two other answers are allowed, alone on the first line and with one short sentence why:
NOT A PROBLEM: <why>   when these are not copies of one rule, or they differ on purpose
CANNOT FIX: <why>      when a safe fix needs a decision a person has to make
Do not use them to avoid work: a real drift must be fixed.
Write the reason in English, whatever other instructions you have."""

_OPINION = re.compile(r"^\W*(NOT A PROBLEM|CANNOT FIX)\W*:\s*(.+)", re.I)
_BLOCK = re.compile(r"=== FILE: (\S+) ===\n(.*?)\n=== END ===", re.S)
_FENCE = re.compile(r"^```[\w-]*\n|\n```$")


@dataclass
class Step:
    verdict: str  # first line of the agent report
    tests: str  # PASS | FAIL | not run
    wrote: list[str] = field(default_factory=list)


@dataclass
class Result:
    fixed: bool
    reason: str
    steps: list[Step]
    diff: str
    changed: dict[str, str]  # relative path -> new text
    scope: str = ""  # which problems were fixed, for the console
    saved: dict[str, str | None] = field(default_factory=dict)  # originals, for undo
    problems: int = 0  # how many problems this run set out to fix
    opinions: list["Opinion"] = field(default_factory=list)  # problems the model would not fix
    incomplete: bool = False


@dataclass(frozen=True)
class Opinion:
    kind: str  # NOT A PROBLEM | CANNOT FIX
    why: str
    finding: Finding


def _blocking(f: Finding, fail_on: str) -> bool:
    return not f.ignored and RISK_ORDER[f.risk] >= RISK_ORDER[fail_on]


def repair(root: Path, cfg: Config, ask: Callable[[str, str], str], tries: int = 3,
           test_command: str | None = None, on_send: Callable[[list[str]], None] = lambda files: None,
           base: str | None = None) -> Result:
    """Fix the blocking problems one at a time, worst first, in place.

    With `base`, only problems your changes since that revision brought in, when there are any;
    otherwise every problem. `cfg` is read before the first change, so the model cannot relax its gate.
    On any error or Ctrl+C every file goes back. The caller keeps or undoes a finished run.
    """
    original = pipeline.run(root, cfg, base)
    blocking = [f for f in original.findings if _blocking(f, cfg.fail_on)]
    new = [f for f in blocking if f.introduced_by_patch] if base else []
    targets = {f.id for f in (new or blocking)}
    known = {f.id for f in original.findings}  # a problem the model creates is a target too
    scope = (f"{len(new)} problem(s) from your changes since {base}" if new
             else f"all {len(blocking)} problem(s) in the project")
    saved: dict[str, str | None] = {}
    declined: dict[str, Opinion] = {}
    tests_before, _ = _tests(test_command, root) if targets and not original.incomplete else ("not run", "")
    steps: list[Step] = []
    seen: list[frozenset[str]] = []
    history = ""
    rounds = tries * max(1, len(targets))
    reason = f"no fix after {rounds} answers"
    try:
        for attempt in range(rounds + 1):
            report = pipeline.run(root, cfg, original.base or base) if attempt else original
            if report.incomplete:
                state, detail = verdict(report, cfg.fail_on)
                reason = f"{state}, {detail}"
                steps.append(Step(reason, "not run"))
                _restore_files(root, saved)
                return Result(False, reason, steps, "", {}, scope, problems=len(targets), incomplete=True)
            problems = sorted((f for f in report.findings if _blocking(f, cfg.fail_on)
                               and (f.id in targets or f.id not in known) and f.id not in declined),
                              key=lambda f: -RISK_ORDER[f.risk])
            tests, failure = (_tests(test_command, root) if attempt else (tests_before, "")) if targets else ("not run", "")
            state = "BLOCKED" if problems else "PASSED"
            steps.append(Step(f"{state} problems={len(problems)}", tests))
            if not problems and (tests != "FAIL" or tests_before == "FAIL"):
                reason = ("nothing to fix" if attempt == 0 and not declined else
                          f"the AI did not fix {len(declined)} problem(s)" if declined else
                          "passed" if tests != "FAIL" else "passed; the tests were failing before too")
                break
            ids = frozenset(f.id for f in problems)
            if seen and ids == seen[-1] and attempt > 1:
                reason = "stuck: the same problem came back after a fix"
                break
            seen.append(ids)
            if attempt == rounds:
                break
            focus = problems[:1]  # one problem per answer keeps the prompt small
            text = to_agent(dataclasses.replace(report, findings=focus, risk=focus[0].risk if focus else "LOW"),
                            cfg.fail_on)
            files = sorted({c.loc.file for f in focus for c in f.locations} or set(saved))
            on_send(files)
            prompt = (f"{history}Checker output:\n{text}\n"
                      + (f"Test failures:\n{failure[-3000:]}\n" if tests == "FAIL" else "")
                      + "Files:\n" + "\n".join(f"=== FILE: {n} ===\n{(root / n).read_text(encoding='utf-8')}\n=== END ==="
                                               for n in files if (root / n).is_file()))
            answer = ask(SYSTEM, prompt)
            opinion = _OPINION.match(answer.strip())
            if opinion and focus and not _BLOCK.search(answer):  # the model says why, the person decides
                declined[focus[0].id] = Opinion(opinion[1].upper(), opinion[2].strip().splitlines()[0], focus[0])
                continue
            steps[-1].wrote = _write(answer, root, saved)
            history = f"Your previous answer changed: {', '.join(steps[-1].wrote) or 'nothing'}.\n"
    except BaseException:
        _restore_files(root, saved)
        raise
    changed = {n: (root / n).read_text(encoding="utf-8") for n in saved if (root / n).is_file()}
    changed = {n: t for n, t in changed.items() if t != saved[n]}
    diff = "".join("".join(difflib.unified_diff(
        (saved[n] or "").splitlines(True), t.splitlines(True), f"a/{n}", f"b/{n}")) for n, t in sorted(changed.items()))
    if saved:
        out = root / OUT
        out.mkdir(exist_ok=True)
        (out / BACKUP).write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / DIFF).write_text(diff, encoding="utf-8", newline="\n")
        (out / HTML).write_text(html_diff.render({n: (saved[n], t) for n, t in changed.items()},
                                                 f"ruledrift fix · {root.resolve().name}"), encoding="utf-8")
    ok = reason.startswith(("passed", "nothing"))
    return Result(ok, reason, steps, diff, changed, scope, saved, len(targets), list(declined.values()))


def undo(root: Path, saved: dict[str, str | None] | None = None) -> list[str]:
    """Put every saved file back; without `saved`, use the backup of the last run."""
    backup = root / OUT / BACKUP
    if saved is None:
        if not backup.is_file():
            return []
        saved = json.loads(backup.read_text(encoding="utf-8"))
    _restore_files(root, saved)
    backup.unlink(missing_ok=True)
    return sorted(saved)


def _restore_files(root: Path, saved: dict[str, str | None]) -> None:
    for name, text in saved.items():
        target = root / name
        if text is None:
            target.unlink(missing_ok=True)
        else:
            target.write_text(text, encoding="utf-8", newline="")


def _write(answer: str, root: Path, saved: dict[str, str | None]) -> list[str]:
    """Only source files inside the project; settings and anything else are never written.
    The original of each file is kept in `saved` before its first change."""
    wrote = []
    for name, body in _BLOCK.findall(answer):
        target = (root / name).resolve()
        if root.resolve() not in target.parents or target.suffix not in EXTENSIONS or OUT in target.parts:
            continue
        rel = target.relative_to(root.resolve()).as_posix()
        if rel not in saved:
            saved[rel] = _read_exact(target) if target.is_file() else None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_FENCE.sub("", body.strip()) + "\n", encoding="utf-8", newline="\n")
        wrote.append(rel)
    return wrote


def _read_exact(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as file:  # keep \r\n so undo gives the same bytes
        return file.read()


def _tests(command: str | None, cwd: Path) -> tuple[str, str]:
    if not command:
        return "not run", ""
    argv = shlex.split(command)
    if (argv[0] == "pytest" or argv[1:3] == ["-m", "pytest"]) and shutil.which("uv"):
        # uv brings pytest itself (cached), so nothing has to be installed by hand
        argv = ["uv", "run", "--quiet", "--with", "pytest", "pytest", *argv[1 if argv[0] == "pytest" else 3:]]
    if shutil.which(argv[0]) is None:  # a missing tool is not a failing test
        return f"not run ({argv[0]} not found)", ""
    try:
        done = subprocess.run(providers.command(argv), cwd=cwd, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "FAIL", str(exc)
    return ("PASS" if done.returncode == 0 else "FAIL"), done.stdout + done.stderr
