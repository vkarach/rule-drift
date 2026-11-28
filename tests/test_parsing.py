from ruledrift import adapters, pipeline
from ruledrift.config import Config


def test_pipeline_reports_syntax_error_and_continues(tmp_path, monkeypatch):
    invalid = "a_broken.py"
    valid = "b_valid.py"
    valid_source = b"def can_dispatch(o):\n    return o.ready and not o.hold\n"
    (tmp_path / invalid).write_bytes(b"def broken(:\n")
    (tmp_path / valid).write_bytes(valid_source)
    parsed_files = {}

    def record(file, tree, source):
        parsed_files[file] = (tree.root_node.has_error, source)
        return []

    monkeypatch.setitem(adapters.ADAPTERS, "python", record)

    report = pipeline.run(tmp_path, Config())

    assert report.skipped == [invalid]
    assert parsed_files[valid] == (False, valid_source)
