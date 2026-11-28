import pytest

from ruledrift.experiment import coupling
from ruledrift.experiment.patcher import PatchError
from ruledrift.model import Fragment, Location

RULE = "def ok(flag):\n    return flag\n"
SPAN = (RULE.index("return flag") + len("return "), len(RULE) - 1)


def fragment(span=SPAN, file="rules.py", language="python", symbol="ok"):
    return Fragment(language, Location(file, 2, 2), span, symbol, "accept", (), (), "flag")


def project(folder, test):
    (folder / "rules.py").write_text(RULE, encoding="utf-8", newline="\n")
    (folder / "test_rules.py").write_text(test, encoding="utf-8")
    return folder


PASSING = "def test_ok():\n    assert True\n"


@pytest.mark.parametrize(
    "target, message",
    [
        (fragment(file="gone.py", symbol=""), "Target file not found"),
        (fragment(span=(0, 999)), "Invalid byte span"),
        (fragment(span=(0, 3)), "invalid syntax"),
    ],
)
def test_target_that_cannot_be_mutated_is_an_error(tmp_path, target, message):
    result = coupling.measure_coupling(project(tmp_path, PASSING), target)

    assert (result.status, result.tests_reacted, result.unified_diff) == ("error", (), "")
    assert message in result.error
    assert result.target.startswith(f"{target.loc.file}:2")


def test_red_baseline_is_not_measured(tmp_path):
    result = coupling.measure_coupling(project(tmp_path, "def test_no():\n    assert False\n"), fragment())

    assert (result.status, result.baseline_passed) == ("baseline_failed", ())


def test_baseline_over_the_timeout_is_not_measured(tmp_path):
    result = coupling.measure_coupling(project(tmp_path, "import time\ntime.sleep(60)\n"), fragment(), timeout=3)

    assert (result.status, result.error) == ("timeout", "Baseline tests timed out after 3s.")


def test_mutated_run_over_the_timeout_keeps_the_diff(tmp_path):
    test = "import time\nfrom rules import ok\n\ndef test_ok():\n    if not ok(True):\n        time.sleep(60)\n"
    result = coupling.measure_coupling(project(tmp_path, test), fragment(), timeout=10)

    assert (result.status, result.error) == ("timeout", "Mutated test run timed out after 10s.")
    assert "+    return not (flag)" in result.unified_diff


@pytest.mark.parametrize("language", ["javascript", "typescript"])
def test_javascript_condition_is_negated_in_its_own_syntax(language):
    assert coupling._build_canary_negation(fragment(language=language), " a && b ") == "!(a && b)"


def test_unsupported_language_cannot_be_negated():
    with pytest.raises(PatchError, match="Unsupported language"):
        coupling._build_canary_negation(fragment(language="ruby"), "a")
