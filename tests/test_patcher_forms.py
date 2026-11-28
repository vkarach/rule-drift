import pytest

from ruledrift.experiment.patcher import PatchError, build_patched_condition, patch_files, resolve_candidate_object
from ruledrift.model import Fragment, Location


def fragment(tree=("attr", "$0", "ready"), bindings=(("$0", "o"),), span=(0, 7), language="python"):
    return Fragment(language, Location("rules.py", 1, 1), span, "f", "accept", tree, bindings, "")


@pytest.mark.parametrize(
    "tree, bindings, name",
    [
        (("and", ("attr", ("var", "$0"), "ready"), "flag", ()), (("$0", "o"),), "o"),
        (("attr", ("attr", "$0", "user"), "ready"), (("$0", "o"),), "o"),
        (("attr", "order", "ready"), (), "order"),
        (("name", "$0"), (("$0", "o"),), "o"),
    ],
)
def test_object_to_patch_is_found_through_the_tree_or_the_bindings(tree, bindings, name):
    assert resolve_candidate_object(fragment(tree, bindings)) == name


def test_unsupported_language_is_not_patched():
    with pytest.raises(PatchError, match="Unsupported language"):
        build_patched_condition(fragment(language="ruby"), "o.ready", "label")


@pytest.mark.parametrize(
    "files, fragments, attribute, message",
    [
        ({"rules.py": "o.ready"}, [fragment()], "", "Invalid attribute name"),
        ({"rules.py": "o.ready"}, [fragment()], "a.b", "Invalid attribute name"),
        ({"rules.py": "o.ready"}, [], "label", "No fragments"),
        ({}, [fragment()], "label", "Missing source content"),
        ({"rules.py": "o.ready"}, [fragment(), fragment(span=(2, 5))], "label", "Overlapping spans"),
        ({"rules.py": "o.ready"}, [fragment(span=(-1, 3))], "label", "Invalid byte span"),
        ({"rules.py": "o.ready"}, [fragment(span=(0, 99))], "label", "Invalid byte span"),
        ({"rules.py": "o.ready"}, [fragment(span=(2, 2))], "label", "Invalid byte span"),
    ],
)
def test_unsafe_patch_request_is_refused(files, fragments, attribute, message):
    with pytest.raises(PatchError, match=message):
        patch_files(files, fragments, attribute)


def test_same_span_listed_twice_is_patched_once():
    result = patch_files({"rules.py": "o.ready"}, [fragment(), fragment()], "label")

    assert result.patched_files == {"rules.py": "(o.ready) and o.label"}
    assert result.patched_locations == ("rules.py:1",)
