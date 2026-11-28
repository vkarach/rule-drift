import pytest

from ruledrift import adapters, pipeline
from ruledrift.config import Config


def test_pipeline_reports_syntax_error_and_continues(tmp_path, monkeypatch):
    invalid = "a_broken.py"
    valid = "b_valid.py"
    valid_source = b"def can_dispatch(o):\n    return o.ready and not o.hold\n"
    (tmp_path / invalid).write_bytes(b"def broken(:\n")
    (tmp_path / valid).write_bytes(valid_source)
    parsed_files = {}

    def record(file, tree, source, **kwargs):
        parsed_files[file] = (tree.root_node.has_error, source)
        return []

    monkeypatch.setitem(adapters.ADAPTERS, "python", record)

    report = pipeline.run(tmp_path, Config())

    assert report.skipped == [invalid]
    assert parsed_files[valid] == (False, valid_source)


@pytest.mark.parametrize(("filename", "source"), [
    ("rules.js", "const n; const valid = o => o.ready && !o.hold;"),
    ("rules.py", "def valid(o):\n    return o.ready and not o.hold\nreturn False\n"),
])
def test_contextual_syntax_errors_are_reported(tmp_path, filename, source):
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")

    assert pipeline.run(path, Config()).skipped == [filename]


def test_const_in_for_of_loop_is_valid(tmp_path):
    path = tmp_path / "rules.js"
    path.write_text(
        "function valid(orders) { for (const order of orders) { if (order.hold) return false; } }",
        encoding="utf-8",
    )

    assert pipeline.run(path, Config()).skipped == []
