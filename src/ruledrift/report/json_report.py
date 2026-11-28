import json
from dataclasses import asdict

from ..model import Experiment, Finding, Fragment, Location, PathResult, Report


def to_json(report: Report) -> str:
    """Byte-stable: sorted keys, no timestamps."""
    return json.dumps(asdict(report), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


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
