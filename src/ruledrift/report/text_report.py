from ..model import Finding, Report


def to_text(report: Report) -> str:
    lines = [f"RISK {report.risk}  ({len(report.findings)} findings)"]
    if count := len(report.unreadable):
        paths = "path" if count == 1 else "paths"
        lines.insert(0, f"INCOMPLETE CHECK, not a pass: {count} {paths} could not be read")
    older = [f for f in report.findings if report.base and not f.introduced_by_patch]
    lines += [_row(f) for f in report.findings if f not in older]
    if older:
        lines.append("older findings, not part of the verdict:")
        lines += [_row(f) for f in older]
    for file in report.skipped:
        lines.append(f"  syntax error, partially parsed: {file}")
    lines += [f"  cannot read: {path}" for path in report.unreadable]
    lines.append(f"tool {report.tool_version}  input {report.input_hash[:12]}")
    return "\n".join(lines) + "\n"


def _row(finding: Finding) -> str:
    where = ", ".join(f"{c.loc.file}:{c.loc.start_line}" for c in finding.locations)
    return f"  {finding.rule} {finding.risk}  {where}"
