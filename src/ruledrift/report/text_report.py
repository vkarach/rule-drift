from ..model import Report


def to_text(report: Report) -> str:
    lines = [f"RISK {report.risk}  ({len(report.findings)} findings)"]
    for f in report.findings:
        where = ", ".join(f"{c.loc.file}:{c.loc.start_line}" for c in f.locations)
        lines.append(f"  {f.rule} {f.risk}  {where}")
    for file in report.skipped:
        lines.append(f"  syntax error, partially parsed: {file}")
    lines.append(f"tool {report.tool_version}  input {report.input_hash[:12]}")
    return "\n".join(lines) + "\n"
