"""Console output. The first line is the verdict, the only colored text."""
import os
import sys
import textwrap

from ..model import RISK_ORDER, Finding, Report
from ..rules import RULES

# truecolor, so terminal themes cannot repaint the verdict (a gray "red" hides BLOCKED)
_STYLE = {"red": "1;38;2;255;85;85", "green": "1;38;2;63;185;80", "yellow": "1;38;2;245;197;66", "dim": "2"}


def use_color(stream=sys.stdout) -> bool:
    """Color only on a real terminal; NO_COLOR (no-color.org) turns it off."""
    return stream.isatty() and "NO_COLOR" not in os.environ


def _paint(text: str, style: str, color: bool) -> str:
    return f"\033[{_STYLE[style]}m{text}\033[0m" if color else text


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _where(finding: Finding) -> str:
    return ", ".join(f"{c.loc.file}:{c.loc.start_line}" for c in finding.locations)


def _title(finding: Finding) -> str:
    """Plain words a developer sees in the code: a condition, not a "business rule"."""
    if finding.rule == "RD001":
        return f"Same condition copied in {len(finding.locations)} places"
    if finding.rule == "RD002":
        return "Copied conditions no longer match"
    if finding.rule == "RD003":
        return "This patch copies an existing condition"
    return RULES.get(finding.rule, finding.rule)


_WIDTH = 100  # fixed, so the output does not depend on the terminal
_INDENT = 14  # "   " + label column


def _row(label: str, value: str, color: bool) -> list[str]:
    """`label  value`, the value wrapped under itself."""
    parts = textwrap.wrap(value, _WIDTH - _INDENT, break_long_words=False, break_on_hyphens=False) or [""]
    head = "   " + _paint(label.ljust(_INDENT - 3), "dim", color) if label else " " * _INDENT
    return [head + parts[0]] + [" " * _INDENT + part for part in parts[1:]]


def _problem(n: int, finding: Finding, color: bool = False) -> list[str]:
    lines = [f"{n}. {_title(finding)}  [{finding.rule} · {finding.risk}]"]
    if finding.locations:
        lines += _row("condition", " ".join(finding.locations[0].text.split()), color)
    width = max((len(f"{c.loc.file}:{c.loc.start_line}") for c in finding.locations), default=0) + 3
    for i, c in enumerate(finding.locations):
        where = f"{c.loc.file}:{c.loc.start_line}"
        lines += _row("copies" if i == 0 else "", (where.ljust(width) + c.symbol + (f" ({c.decision})" if c.decision else "")).rstrip(), color)
    why = [d for d in finding.difference if not d.startswith("witness: ")]
    examples = [d.removeprefix("witness: ") for d in finding.difference if d.startswith("witness: ")]
    for label, values in (("why", why), ("example", examples)):
        for i, value in enumerate(values):
            lines += _row(label if i == 0 else "", value, color)
    if finding.hint:
        lines += _row("fix", finding.hint, color)
    return lines


def split(report: Report) -> tuple[list[Finding], list[Finding]]:
    """Findings that decide the verdict, and older or ignored ones listed apart."""
    older = [f for f in report.findings if f.ignored or (report.base and not f.introduced_by_patch)]
    return [f for f in report.findings if f not in older], older


def verdict(report: Report, fail_on: str) -> tuple[str, str]:
    """(state, detail): state is BLOCKED, PASSED or INCOMPLETE CHECK."""
    judged, _ = split(report)
    if count := len(report.unreadable):  # an incomplete check is never a pass
        return "INCOMPLETE CHECK", f"not a pass: {_plural(count, 'path')} could not be read"
    if count := len(report.critical):
        return "INCOMPLETE CHECK", f"not a pass: {_plural(count, 'condition')} could not be analysed"
    if RISK_ORDER[report.risk] >= RISK_ORDER[fail_on]:
        return "BLOCKED", _plural(len(judged), 'problem')
    if judged:
        return "PASSED", f"{_plural(len(judged), 'problem')} below the {fail_on} limit"
    if report.coverage and report.coverage["eligible"] == 0:
        return "PASSED", "no eligible conditions to compare"
    return "PASSED", "no problems found"


_LOOK = {"BLOCKED": ("✗ BLOCKED", "red", " — "), "PASSED": ("✓ PASSED", "green", " — "),
         "INCOMPLETE CHECK": ("INCOMPLETE CHECK", "yellow", ", ")}


def to_text(report: Report, fail_on: str = "MEDIUM", color: bool = False,
            details: list[tuple[str, str]] | None = None) -> str:
    """Verdict and problems; `details` (code statistics, from --verbose) adds the bookkeeping lines."""
    judged, older = split(report)
    state, detail = verdict(report, fail_on)
    label, style, sep = _LOOK[state]
    verdict_line = _paint(label, style, color) + sep + detail

    lines = [verdict_line]
    for n, finding in enumerate(judged, 1):
        lines += [""] + _problem(n, finding, color)
    if older:
        lines += ["", _paint(f"older findings, not part of the verdict: {len(older)}", "dim", color)]
        for f in older:
            note = "ignored" if f.ignored else "not touched by this patch"
            lines.append(_paint(f"   {f.rule} · {f.risk}  {_where(f)}  ({note})", "dim", color))
    lines[1:1] = [f"  cannot read: {path}" for path in report.unreadable] + [
        _paint(f"  critical: {entry}", "red", color) for entry in report.critical]
    if report.coverage:
        lines.append("  coverage: files read={files_read}, predicates extracted={extracted}, "
                     "eligible={eligible}".format(**report.coverage))
    lines.extend(f"  analysis limit: {note}" for note in report.analysis_notes[:10])
    if len(report.analysis_notes) > 10:
        lines.append(f"  all {len(report.analysis_notes)} analysis notes are in report.json")
    if report.skipped:
        lines += ["", "Partially parsed (syntax errors): " + ", ".join(report.skipped)]
    if report.experiment:
        lines += [""] + experiment_lines(report.experiment)

    if details is not None:
        lines += [""] + _details(report, details, color)
    footer = [f"ruledrift {report.tool_version}"]
    if report.base:
        footer.append(f"base {report.base[:12]}")
    footer.append(f"input {report.input_hash[:12]}")  # the run id: same input, same verdict
    lines += ["", _paint(" · ".join(footer), "dim", color)]
    return "\n".join(lines) + "\n"


def _details(report: Report, stats: list[tuple[str, str]], color: bool) -> list[str]:
    """--verbose: what was read, what could be compared and where the analysis stopped."""
    lines = [_paint("details", "dim", color)]
    for label, value in stats:
        lines += _row(label, value, color)
    if report.coverage:
        lines += _row("conditions", "{extracted} found, {eligible} compared".format(**report.coverage), color)
    for i, note in enumerate(report.analysis_notes):
        lines += _row("limits" if i == 0 else "", note, color)
    return lines


def experiment_lines(e) -> list[str]:
    """What one edit does to every path, next to editing every copy."""
    if not e.paths:
        return [f"Experiment: {e.error or 'no probes were run'}"]
    missed = [p.name for p in e.paths if p.after_one_edit != "PASS"]
    if missed:
        head = (f"Experiment: one edit in {e.target} misses {_plural(len(missed), 'path')} "
                f"({', '.join(missed)}); {_plural(e.edits_required, 'edit')} needed")
    else:
        head = f"Experiment: one edit in {e.target} reaches every path"
    every = f"every copy ({_plural(e.edits_required, 'edit')})"
    width = max(len(p.name) for p in e.paths) + 4
    lines = [head, f"   require {e.attribute}",
             "   " + "".ljust(width) + "one edit".ljust(12) + every]
    lines += ["   " + p.name.ljust(width) + p.after_one_edit.ljust(12) + p.after_all_edits
              + (f"  ({p.note})" if p.note else "") for p in e.paths]
    lines.append(f"   existing tests after every edit: {e.tests_after or 'not run'}")
    if e.error:
        lines.append(f"   stopped: {e.error}")
    return lines


def not_checked(reason: str, color: bool = False) -> str:
    """No verdict: the check itself could not run (exit code 2)."""
    return _paint("! NOT CHECKED", "yellow", color) + f" — {reason}\n"


if __name__ == "__main__":  # preview: python -m ruledrift.report.text_report report.json [FAIL_ON]
    from pathlib import Path

    from .json_report import from_json

    report = from_json(Path(sys.argv[1]).read_text(encoding="utf-8"))
    sys.stdout.write(to_text(report, sys.argv[2] if len(sys.argv) > 2 else "MEDIUM", use_color()))
