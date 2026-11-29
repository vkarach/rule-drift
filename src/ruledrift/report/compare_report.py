"""`ruledrift compare A B`: two checks side by side, which one is easier to change."""
import json

from ..model import RISK_ORDER, Report
from .json_report import report_dict
from .text_report import _LOOK, _paint, _problem, split, verdict

_ROWS = (("verdict", "verdict"), ("risk", "risk"), ("copies", "copies"),
         ("edits per rule change", "edits"), ("drifted rules", "drifted"))


def summary(report: Report, fail_on: str) -> dict:
    judged, _ = split(report)
    return {
        "verdict": verdict(report, fail_on)[0],
        "risk": report.risk,
        "copies": sum(len(f.locations) for f in judged),
        "edits": max((f.edits_required for f in judged), default=1),  # one place when nothing is copied
        "drifted": sum(f.rule == "RD002" for f in judged),
    }


def _headline(names, sums) -> str:
    (na, a), (nb, b) = zip(names, sums)
    if a["risk"] != b["risk"]:
        better, worse = (na, nb) if RISK_ORDER[a["risk"]] < RISK_ORDER[b["risk"]] else (nb, na)
        lo, hi = sorted((a["risk"], b["risk"]), key=RISK_ORDER.__getitem__)
        return f"{better} is easier to change: {lo} vs {hi}"
    if a["edits"] != b["edits"]:
        better = na if a["edits"] < b["edits"] else nb
        lo, hi = sorted((a["edits"], b["edits"]))
        return f"{better} is easier to change: {lo} vs {hi} edits per rule change"
    return f"no difference: both {a['risk']}, {a['edits']} edits per rule change"


def to_compare(a: Report, b: Report, names: tuple[str, str], fail_on=("MEDIUM", "MEDIUM"), color=False) -> str:
    sums = [summary(r, f) for r, f in zip((a, b), fail_on)]
    width = max(len(label) for label, _ in _ROWS) + 2
    col = max(len(n) for n in names) + 4
    col = max(col, len("INCOMPLETE CHECK") + 2)
    lines = [_headline(names, sums), "", " " * width + "".join(n.ljust(col) for n in names).rstrip()]
    for label, key in _ROWS:
        cells = []
        for s in sums:
            value = s[key]
            if key == "verdict":
                text, style, _ = _LOOK[value]
                cells.append(_paint(text, style, color) + " " * (col - len(text)))
            else:
                cells.append(str(value).ljust(col))
        lines.append(label.ljust(width) + "".join(cells).rstrip())
    for name, report in zip(names, (a, b)):
        judged, _ = split(report)
        if judged or report.incomplete:
            lines += ["", f"{name}:"] + [f"  cannot read: {p}" for p in report.unreadable]
            lines += [f"  critical: {c}" for c in report.critical]
            for n, finding in enumerate(judged, 1):
                lines += _problem(n, finding)
    footer = [f"ruledrift {a.tool_version}"] + [f"{n} input {r.input_hash[:12]}" for n, r in zip(names, (a, b))]
    lines += ["", _paint(" · ".join(footer), "dim", color)]
    return "\n".join(lines) + "\n"


def to_compare_json(a: Report, b: Report, names: tuple[str, str], fail_on=("MEDIUM", "MEDIUM")) -> str:
    """Byte-stable like report.json: both reports with their summaries."""
    sides = {key: {"name": n, "summary": summary(r, f), "report": report_dict(r)}
             for key, n, r, f in zip(("a", "b"), names, (a, b), fail_on)}
    return json.dumps(sides, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def names_for(path_a, path_b) -> tuple[str, str]:
    """Short folder names, full paths only when the short ones clash."""
    short = (path_a.name or str(path_a), path_b.name or str(path_b))
    return short if short[0] != short[1] else (str(path_a), str(path_b))
