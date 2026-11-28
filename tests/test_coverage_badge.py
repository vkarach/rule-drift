import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


def load_badge():
    spec = spec_from_file_location("coverage_badge", Path(__file__).resolve().parents[1] / "tools" / "coverage_badge.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("percent", "color"),
    [("100", "93c3a9"), ("90", "93c3a9"), ("89", "d9a441"), ("75", "d9a441"), ("74", "d9534f")],
)
def test_badge_is_one_line_with_the_total_colored_by_level(tmp_path, capsys, percent, color):
    report = tmp_path / "coverage.json"
    report.write_text(json.dumps({"totals": {"percent_covered_display": percent}}), encoding="utf-8")

    code = load_badge().main([str(report)])
    out = capsys.readouterr().out

    assert (code, out.count("\n"), json.loads(out)) == (0, 1, {
        "schemaVersion": 1,
        "label": "coverage",
        "message": f"{percent}%",
        "color": color,
        "labelColor": "282a30",
    })
