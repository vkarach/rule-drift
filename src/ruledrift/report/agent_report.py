"""Compact plain text for an AI coding agent: never colored, same input gives the same bytes."""
from ..model import RISK_ORDER, Finding, Report
from .text_report import _title, split, verdict


def _at(f) -> str:
    return ", ".join(
        f"{c.loc.file}:{c.loc.start_line}" + (f" ({c.symbol})" if c.symbol else "") for c in f.locations)


def _blocks(f: Finding, fail_on: str) -> bool:
    """True when this finding alone is enough to fail the gate."""
    return not f.ignored and RISK_ORDER[f.risk] > RISK_ORDER[fail_on]


def to_agent(report: Report, fail_on: str = "MEDIUM") -> str:
    judged, older = split(report)
    state = verdict(report, fail_on)[0].split()[0]  # "INCOMPLETE CHECK" -> INCOMPLETE
    lines = [f"RULEDRIFT {state} risk={report.risk} problems={len(judged)} fail_on={fail_on}"]
    lines += [f"cannot read: {path}" for path in report.unreadable]
    lines += [f"critical: {entry}" for entry in report.critical]
    if report.coverage:
        lines.append("coverage: extracted={extracted} eligible={eligible}".format(**report.coverage))
    lines.extend(f"analysis limit: {note}" for note in report.analysis_notes)
    for f in judged:
        lines.append(f"[{f.rule} {f.risk}] id={f.id} {_title(f)}")
        lines.append(f"  at: {_at(f)}")
        if f.locations:
            lines.append(f"  condition: {f.locations[0].text}")
        lines += [f"  difference: {d}" for d in f.difference]
        if f.hint:
            lines.append(f"  fix: {f.hint}")
        lines.append("  gate: blocks" if _blocks(f, fail_on) else f"  gate: below {fail_on}")
    if (e := report.experiment) and e.paths:
        missed = [p.name for p in e.paths if p.after_one_edit != "PASS"]
        lines.append(f"experiment: require {e.attribute}; one edit in {e.target} misses "
                     f"{', '.join(missed) or 'nothing'}; edits required {e.edits_required}")
    for f in older:
        lines.append(f"older, not judged: {f.rule} " + ", ".join(f"{c.loc.file}:{c.loc.start_line}" for c in f.locations))
    if state == "INCOMPLETE":
        lines.append("next: some files or conditions could not be analysed; tell a person, this is not a pass.")
    elif judged and state == "BLOCKED":
        lines.append("next: fix every problem above, then run the same command again. "
                     "Never add ids to the ignore list yourself.")
    elif judged:
        lines.append("next: problems are below the limit; fix them if cheap, then you can hand the code over.")
    elif report.coverage and report.coverage["eligible"] == 0:
        lines.append("next: no eligible predicates were compared.")
    elif report.analysis_notes:
        lines.append("next: review the listed analysis limits.")
    else:
        lines.append("next: no problems, you can hand the code over.")
    return "\n".join(lines) + "\n"
