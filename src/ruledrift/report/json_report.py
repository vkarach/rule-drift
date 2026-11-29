import json
from dataclasses import asdict

from ..model import Experiment, Finding, Fragment, Location, PathResult, Report


def report_dict(report: Report) -> dict:
    """Keep optional evidence fields absent in legacy report shapes."""
    data = asdict(report)
    if not report.coverage:
        del data["coverage"]
    if not report.analysis_notes:
        del data["analysis_notes"]
    if not report.critical:
        del data["critical"]
    for finding in data["findings"]:
        for location in finding["locations"]:
            if not location["decision"]:
                del location["decision"]
    return data


def to_json(report: Report) -> str:
    return json.dumps(report_dict(report), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _tuples(value):
    return tuple(_tuples(v) for v in value) if isinstance(value, list) else value


def _fragment(d: dict) -> Fragment:
    return Fragment(**{
        **d,
        "loc": Location(**d["loc"]),
        "span": tuple(d["span"]),
        "tree": _tuples(d["tree"]),
        "bindings": _tuples(d["bindings"]),
    })


def from_json(text: str) -> Report:
    """Inverse of to_json, for reports and agents that read report.json."""
    d = json.loads(text)
    d["findings"] = [
        Finding(**{
            **f,
            "locations": tuple(_fragment(c) for c in f["locations"]),
            "difference": tuple(f["difference"]),
        })
        for f in d["findings"]
    ]
    if experiment := d.get("experiment"):
        paths = tuple(PathResult(**p) for p in experiment["paths"])
        d["experiment"] = Experiment(**{**experiment, "paths": paths})
    return Report(**d)
