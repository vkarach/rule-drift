import json

from ..model import Finding, Report
from ..risk import for_rule
from ..rules import RULES
from .text_report import _title, split

_LEVEL = {"HIGH": "error", "MEDIUM": "warning", "LOW": "note"}


def _result(f: Finding) -> dict:
    text = _title(f) + (". " + f.hint if f.hint else "")
    text = " ".join([text, *f.difference])
    return {
        "ruleId": f.rule,
        "level": _LEVEL[f.risk],
        "message": {"text": text},
        "locations": [{"physicalLocation": {
            "artifactLocation": {"uri": c.loc.file.replace("\\", "/"), "uriBaseId": "%SRCROOT%"},
            "region": {"startLine": c.loc.start_line, "endLine": c.loc.end_line},
        }} for c in f.locations],
        "partialFingerprints": {"ruledriftFindingId": f.id},
        "properties": {"risk": f.risk, "editsRequired": f.edits_required},
    }


def to_sarif(report: Report) -> str:
    """SARIF 2.1.0 for VS Code and GitHub code scanning. Byte-stable."""
    judged, older = split(report)
    results = [_result(f) for f in judged]
    for f in older:
        r = _result(f)
        if f.ignored:
            r["suppressions"] = [{"kind": "external"}]
        else:
            r["baselineState"] = "unchanged"
        results.append(r)
    rules = [{"id": rid, "name": rid, "shortDescription": {"text": text},
              "defaultConfiguration": {"level": _LEVEL[for_rule(rid)]}}
             for rid, text in RULES.items()]
    run = {
        "tool": {"driver": {"name": "RuleDrift", "version": report.tool_version,
                            "informationUri": "https://github.com/vkarach/rule-drift", "rules": rules}},
        "results": results,
        "invocations": [{
            "executionSuccessful": not report.incomplete,
            "toolExecutionNotifications": [
                {"level": "error", "message": {"text": f"cannot read: {p}"}} for p in report.unreadable] + [
                {"level": "error", "message": {"text": f"critical: {c}"}} for c in report.critical],
        }],
    }
    if report.coverage:
        run["properties"] = {"coverage": report.coverage}
    run["invocations"][0]["toolExecutionNotifications"].extend(
        {"level": "note", "message": {"text": message}} for message in report.analysis_notes
    )
    doc = {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0", "runs": [run]}
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
