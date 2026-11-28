"""Forms that AI agents write: local names for a rule, and rules split into early exits."""
import pytest

from ruledrift import config, pipeline


def _rules(tmp_path, name, code):
    (tmp_path / name).write_text(code, encoding="utf-8")
    return {f.rule for f in pipeline.run(tmp_path, config.load(tmp_path)).findings}


@pytest.mark.parametrize(("name", "code"), [
    ("a.js", "function portal(o) { const ok = o.ready && !o.hold && o.label; if (!ok) return false; return true; }\n"
             "function api(o) { const ok = o.ready && !o.hold && o.label; if (!ok) return false; return true; }\n"
             "function batch(o) { const ok = o.ready && !o.hold; if (!ok) return false; return true; }\n"),
    ("a.js", "function portal(o) { const { ready, hold, label } = o; return ready && !hold && label; }\n"
             "function api(o) { const { ready, hold, label } = o; return ready && !hold && label; }\n"
             "function batch(o) { const { ready, hold } = o; return ready && !hold; }\n"),
    ("a.py", "def portal(o):\n    ok = o.ready and not o.hold and o.label\n    if not ok:\n        return False\n    return True\n"
             "def api(o):\n    ok = o.ready and not o.hold and o.label\n    if not ok:\n        return False\n    return True\n"
             "def batch(o):\n    ok = o.ready and not o.hold\n    if not ok:\n        return False\n    return True\n"),
    ("a.js", "function portal(o) { if (!o.ready) return false; if (o.hold) return false; return true; }\n"
             "function api(o) { if (!o.ready) return false; if (o.hold) return false; return true; }\n"
             "function batch(o) { if (!o.ready) return false; return true; }\n"),
    ("a.py", "def portal(o):\n    if not o.ready:\n        return False\n    if o.hold:\n        return False\n    return True\n"
             "def api(o):\n    if not o.ready:\n        return False\n    if o.hold:\n        return False\n    return True\n"
             "def batch(o):\n    if not o.ready:\n        return False\n    return True\n"),
], ids=["js-const", "js-destructuring", "py-variable", "js-early-exits", "py-early-exits"])
def test_drifted_copy_is_found(tmp_path, name, code):
    assert "RD002" in _rules(tmp_path, name, code)


def test_one_term_guards_alone_are_not_a_rule(tmp_path):
    code = ("function a(o) { if (!o.ready) return false; return true; }\n"
            "function b(o) { if (!o.ready) return false; return true; }\n")
    assert _rules(tmp_path, "a.js", code) == set()


def test_shared_helper_with_own_access_checks_passes(tmp_path):
    code = ("function canDispatch(o) { return o.ready && !o.hold; }\n"
            "function portal(user, o) { if (!user || !user.isAdmin) return false; return canDispatch(o); }\n"
            "function api(key, o) { if (!key || !key.valid) return false; return canDispatch(o); }\n")
    assert _rules(tmp_path, "a.js", code) == set()
