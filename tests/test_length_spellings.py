import pytest

from ruledrift import config, pipeline


def rules(tmp_path, ext, first, second):
    shapes = {"py": "def f{}(o):\n    return {} and not o.hold\n", "js": "const f{} = (o) => {} && !o.hold;\n"}
    for number, condition in enumerate((first, second)):
        (tmp_path / f"m{number}.{ext}").write_text(shapes[ext].format(number, condition), encoding="utf-8")
    return [f.rule for f in pipeline.run(tmp_path, config.Config()).findings]


@pytest.mark.parametrize("ext, first, second", [
    ("py", "len(o.items) > 0", "len(o.items) != 0"),
    ("py", "len(o.items) > 0", "len(o.items) >= 1"),
    ("py", "len(o.items) > 0", "0 < len(o.items)"),
    ("py", "len(o.items) > 0", "not len(o.items) == 0"),
    ("py", "len(o.items) == 0", "len(o.items) < 1"),
    ("py", "len(o.items) == 0", "not len(o.items) > 0"),
    ("js", "o.items.length > 0", "o.items.length !== 0"),
    ("js", "o.items.length === 0", "o.items.length <= 0"),
])
def test_spellings_of_empty_and_non_empty_are_one_rule(tmp_path, ext, first, second):
    assert rules(tmp_path, ext, first, second) == ["RD001"]


@pytest.mark.parametrize("ext, first, second", [
    ("py", "len(o.items) > 0", "len(o.items) > 1"),
    ("js", "o.items.length >= 1", "o.items.length >= 2"),
    ("py", "o.total > 0", "o.total >= 1"),
])
def test_a_different_boundary_stays_drift(tmp_path, ext, first, second):
    assert rules(tmp_path, ext, first, second) == ["RD002"]


def test_checks_for_empty_and_for_one_element_are_not_reported_as_drift(tmp_path):
    first, second = "Array.isArray(o.dates) && o.dates.length !== 1", "Array.isArray(o.headers) && o.headers.length !== 0"
    assert rules(tmp_path, "js", first, second) == []
