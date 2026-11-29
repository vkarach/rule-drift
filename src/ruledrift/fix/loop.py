"""The repair loop: check -> ask the model -> write in a scratch copy -> tests + check -> repeat.

The model never decides the verdict: `pipeline.run` and the project tests do.
"""
import difflib
import re
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import pipeline, risk
from ..config import Config
from ..experiment.sandbox import NOT_COPIED
from ..parsing import EXTENSIONS
from ..report.agent_report import to_agent
from ..report.text_report import split

SYSTEM = """You fix code that a static checker blocked. The checker found copies of one business rule
that drifted apart. Do what each `fix:` line says: make the copies agree and keep the rule in ONE
shared function that every entry point calls. Keep public function names and signatures. Keep
the behaviour the tests expect. Answer ONLY with whole files, each exactly in this form:
=== FILE: relative/path.ext ===
<full file content>
=== END ===
You may add one new file for the shared function. No explanations."""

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


def repair(root: Path, cfg: Config, ask: Callable[[str, str], str], tries: int = 3,
           test_command: str | None = None, on_send: Callable[[list[str]], None] = lambda files: None) -> Result:
    """`cfg` comes from the original project, so the model cannot relax its own gate."""
    with tempfile.TemporaryDirectory(prefix="ruledrift-fix-") as folder:
        work = Path(folder) / "project"
        shutil.copytree(root, work, ignore=shutil.ignore_patterns(*NOT_COPIED))
        before = _sources(work)
        tests_before, _ = _tests(test_command, work)
        steps: list[Step] = []
        seen: list[frozenset[str]] = []
        history = ""
        reason = f"no fix after {tries} tries"
        for attempt in range(tries + 1):
            report = pipeline.run(work, cfg)
            text = to_agent(report, cfg.fail_on)
            tests, failure = _tests(test_command, work)
            steps.append(Step(text.splitlines()[0], tests))
            blocked = risk.exit_code(report.risk, cfg.fail_on) != 0 or report.unreadable
            if not blocked and (tests != "FAIL" or tests_before == "FAIL"):
                reason = "passed" if tests != "FAIL" else "passed; the tests were failing before too"
                break
            ids = frozenset(f.id for f in split(report)[0])
            if seen and ids == seen[-1] and attempt > 1:
                reason = "stuck: the same problems came back after a fix"
                break
            seen.append(ids)
            if attempt == tries:
                break
            files = sorted({c.loc.file for f in split(report)[0] for c in f.locations})
            on_send(files)
            prompt = (f"{history}Checker output:\n{text}\n"
                      + (f"Test failures:\n{failure[-3000:]}\n" if tests == "FAIL" else "")
                      + "Files:\n" + "\n".join(f"=== FILE: {n} ===\n{(work / n).read_text(encoding='utf-8')}\n=== END ==="
                                               for n in files if (work / n).is_file()))
            answer = ask(SYSTEM, prompt)
            steps[-1].wrote = _write(answer, work)
            history = f"Your previous answer changed: {', '.join(steps[-1].wrote) or 'nothing'}.\n"
        after = _sources(work)
        changed = {n: t for n, t in after.items() if before.get(n) != t}
        diff = "".join("".join(difflib.unified_diff(
            before.get(n, "").splitlines(True), t.splitlines(True), f"a/{n}", f"b/{n}")) for n, t in sorted(changed.items()))
        return Result(reason.startswith("passed"), reason, steps, diff, changed)


def apply(root: Path, changed: dict[str, str]) -> None:
    for name, text in changed.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")


def _write(answer: str, work: Path) -> list[str]:
    """Only source files inside the copy; settings and anything else are never written."""
    wrote = []
    for name, body in _BLOCK.findall(answer):
        target = (work / name).resolve()
        if work.resolve() not in target.parents or target.suffix not in EXTENSIONS:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_FENCE.sub("", body.strip()) + "\n", encoding="utf-8", newline="\n")
        wrote.append(name)
    return wrote


def _sources(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(root.rglob("*")) if p.suffix in EXTENSIONS and p.is_file()
            and not set(p.relative_to(root).parts) & set(NOT_COPIED)}


def _tests(command: str | None, cwd: Path) -> tuple[str, str]:
    if not command:
        return "not run", ""
    try:
        done = subprocess.run(shlex.split(command), cwd=cwd, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "FAIL", str(exc)
    return ("PASS" if done.returncode == 0 else "FAIL"), done.stdout + done.stderr
