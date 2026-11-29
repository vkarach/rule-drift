import pytest

from ruledrift import config, pipeline


def rules(tmp_path, ext, *sources) -> list[str]:
    for number, source in enumerate(sources):
        (tmp_path / f"m{number}.{ext}").write_text(source, encoding="utf-8")
    return [f.rule for f in pipeline.run(tmp_path, config.Config()).findings]


def py(condition: str, name: str) -> str:
    return f"def {name}(o):\n    return {condition}\n"


def two_copies_and_one(copied: str, odd: str) -> list[str]:
    return [py(copied, "portal"), py(copied, "api"), py(odd, "batch")]


@pytest.mark.parametrize(
    "copied, odd",
    [
        ("o.ready and not o.hold", "o.ready and o.hold"),
        ("o.verified and o.balance > 0", "not o.verified and o.balance > 0"),
    ],
)
def test_one_inverted_copy_among_several_is_drift(tmp_path, copied, odd):
    assert rules(tmp_path, "py", *two_copies_and_one(copied, odd)) == ["RD002"]


def test_one_inverted_copy_is_drift_in_javascript(tmp_path):
    js = "export function {}(o) {{\n  return o.ready && {}o.hold;\n}}\n"

    found = rules(tmp_path, "js", js.format("portal", "!"), js.format("api", "!"), js.format("batch", ""))

    assert found == ["RD002"]


@pytest.mark.parametrize(
    "copied, odd",
    [
        ("isinstance(o.v, int) and o.inclusive", "isinstance(o.v, int) and not o.inclusive"),
        ("flag and o.ready", "not flag and o.ready"),
        ("o.ready and o.hold", "not o.ready and not o.hold"),
    ],
    ids=["call", "local", "both-flipped"],
)
def test_weaker_opposites_are_not_attached(tmp_path, copied, odd):
    assert rules(tmp_path, "py", *two_copies_and_one(copied, odd)) == ["RD001"]


def test_two_opposite_rules_that_are_both_reused_stay_apart(tmp_path):
    sources = [*two_copies_and_one("o.ready and o.hold", "o.ready and not o.hold"),
               py("o.ready and not o.hold", "worker")]

    assert rules(tmp_path, "py", *sources) == ["RD001", "RD001"]


def test_an_inverted_flag_before_another_action_is_not_drift(tmp_path):
    work = "def {}(o):\n    if {}:\n        {}(o)\n"

    found = rules(
        tmp_path, "py",
        work.format("portal", "o.ready and o.hold", "park"),
        work.format("api", "o.ready and o.hold", "park"),
        work.format("batch", "o.ready and not o.hold", "ship"),
    )

    assert found == ["RD001"]
