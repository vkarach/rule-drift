import pytest

from ruledrift import adapters, config, parsing, pipeline

SPLIT = {
    "py": "def split(o):\n    if o.hold:\n        return False\n    total = o.sum()\n    if total > {}:\n        return False\n    save(total)\n",
    "js": "function split(o) {{\n  if (o.hold) return false;\n  const total = o.sum();\n  if (total > {}) return false;\n  save(total);\n}}\n",
}
WHOLE = {
    "py": "def whole(o):\n    if o.hold or o.sum() > 100:\n        return False\n    save(o)\n",
    "js": "function whole(o) {\n  if (o.hold || o.sum() > 100) return false;\n  save(o);\n}\n",
}
ANSWERS = {
    "py": 'def answers(o):\n    if o.hold:\n        return "held"\n    total = o.sum()\n    if total > 100:\n        return "large"\n    return None\n',
    "js": 'function answers(o) {\n  if (o.hold) return "held";\n  const total = o.sum();\n  if (total > 100) return "large";\n  return null;\n}\n',
}


def rules(tmp_path, ext, *sources):
    for number, source in enumerate(sources):
        (tmp_path / f"m{number}.{ext}").write_text(source, encoding="utf-8")
    return [f.rule for f in pipeline.run(tmp_path, config.Config()).findings]


@pytest.mark.parametrize("ext", ["py", "js"])
@pytest.mark.parametrize("limit, expected", [(100, "RD001"), (500, "RD002")])
def test_guards_around_a_computed_value_read_as_one_condition(tmp_path, ext, limit, expected):
    assert rules(tmp_path, ext, SPLIT[ext].format(limit), WHOLE[ext]) == [expected]


@pytest.mark.parametrize("ext", ["py", "js"])
def test_different_answers_around_a_computed_value_read_as_one_condition(tmp_path, ext):
    assert "RD001" in rules(tmp_path, ext, ANSWERS[ext], WHOLE[ext])


@pytest.mark.parametrize("language, ext", [("python", "py"), ("javascript", "js")])
def test_a_check_joined_across_a_value_is_still_compared_on_its_own(language, ext):
    source = SPLIT[ext].format(100).encode()

    texts = [fragment.text for fragment in adapters.extract(language, f"m.{ext}", parsing.parse(language, source), source)]

    assert len(texts) == 3 and [texts[0], texts[2]] == ["o.hold", "total > 100"]
    assert "hold" in texts[1] and "total" in texts[1]


@pytest.mark.parametrize("ext", ["py", "js"])
def test_a_joined_condition_is_not_a_copy_of_its_own_last_part(tmp_path, ext):
    source = {
        "py": "def stop(s):\n    if s is None:\n        return\n    request = s.request\n"
              "    if s.done or request.aborted:\n        return\n    s.abort()\n",
        "js": "function stop(s) {\n  if (s == null) return;\n  const request = s.request;\n"
              "  if (s.done || request.aborted) return;\n  s.abort();\n}\n",
    }[ext]

    assert rules(tmp_path, ext, source) == []


@pytest.mark.parametrize("language, source", [
    ("python", b"def f(o):\n    if o.a:\n        return False\n    name = o.name\n    if o.b:\n        return False\n"),
    ("javascript", b"function f(o) {\n  if (o.a) return false;\n  const name = o.name;\n  if (o.b) return false;\n}\n"),
    ("javascript", b"function f(o) {\n  if (o.a) return false;\n  let b = o.b;\n  if (b) return false;\n}\n"),
])
def test_an_unrelated_or_reassignable_value_still_separates_guards(language, source):
    fragments = adapters.extract(language, f"m.{language}", parsing.parse(language, source), source)

    assert fragments[0].text == "o.a"
    assert len(fragments) == 2
