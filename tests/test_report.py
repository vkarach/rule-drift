from pathlib import Path

from fixtures.fragments import PATCH_B

from ruledrift.model import Finding, Report
from ruledrift.report.json_report import to_json
from ruledrift.report.text_report import to_text

SAMPLE = Path(__file__).parent / "fixtures" / "report.json"
SAMPLE_REPORT = Report(
    tool_version="0.1.0",
    config_hash="0" * 64,
    input_hash="1" * 64,
    risk="MEDIUM",
    findings=[
        Finding(
            id="sample-rd001",
            rule="RD001",
            risk="MEDIUM",
            locations=tuple(PATCH_B),
            edits_required=3,
            hint="Extract the rule into one function and call it from portal, api and batch.",
        )
    ],
)


def test_sample_report_matches_the_model():
    assert SAMPLE.read_text(encoding="utf-8") == to_json(SAMPLE_REPORT)


def test_text_report_prints_file_and_line_of_every_copy():
    assert all(loc in to_text(SAMPLE_REPORT) for loc in ("dispatch.py:4", "dispatch.py:5", "dispatch.py:6"))  # every copy, one per line
