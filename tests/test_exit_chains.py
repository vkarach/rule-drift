import pytest

from ruledrift import adapters, config, pipeline
from ruledrift.parsing import parse
from ruledrift.recommend import recommend_finding

PY = 'def check(o):\n    return o.status == "paid" and o.total >= 100 and not o.hold\n'
JS = 'export function check(o) { return o.status === "paid" && o.total >= 100 && !o.hold; }\n'


def _rules(tmp_path, suffix, first, second):
    (tmp_path / f"a.{suffix}").write_text(first, encoding="utf-8")
    (tmp_path / f"b.{suffix}").write_text(second, encoding="utf-8")
    return sorted({f.rule for f in pipeline.run(tmp_path, config.load(tmp_path)).findings})


def _py(*guards, last='    return "ok"\n'):
    return "def check(o):\n" + "".join(f"    if {test}:\n        {exit}\n" for test, exit in guards) + last


def _js(*guards, last='  return "ok";\n'):
    return "export function check(o) {\n" + "".join(f"  if ({test}) {exit}\n" for test, exit in guards) + last + "}\n"


PY_GUARDS = (('o.status != "paid"', 'return "unpaid"'), ("o.total < 100", 'return "low"'), ("o.hold", 'return "held"'))
JS_GUARDS = (('o.status !== "paid"', 'return "unpaid";'), ("o.total < 100", 'return "low";'), ("o.hold", 'return "held";'))


@pytest.mark.parametrize(("suffix", "canonical", "code"), [
    ("py", PY, _py(*PY_GUARDS)),
    ("js", JS, _js(*JS_GUARDS)),
    ("py", PY, _py(PY_GUARDS[0], ("o.total < 100", 'raise Low("low")'), ("o.hold", "return False"), last="    save(o)\n")),
    ("js", JS, _js(JS_GUARDS[0], ("o.total < 100", '{ throw new Error("low"); }'), ("o.hold", "return false;"),
                   last="  save(o);\n")),
    ("py", PY, _py(("o.status != PAID", 'return {"ok": False, "why": "unpaid"}'),
                   ("o.total < 100", 'return {"ok": False, "why": "low"}'), ("o.hold", 'return {"ok": False}'),
                   last='    return {"ok": True}\n').replace("def check", 'PAID = "paid"\n\ndef check')),
    ("js", JS, _js(('o.status !== "paid"', 'return { ok: false, why: "unpaid" };'),
                   ("o.total < 100", 'return { ok: false, why: "low" };'), ("o.hold", "return { ok: false };"),
                   last="  return { ok: true };\n")),
], ids=["py-strings", "js-strings", "py-mixed", "js-mixed", "py-objects", "js-objects"])
def test_exits_with_different_answers_are_one_rule(tmp_path, suffix, canonical, code):
    assert _rules(tmp_path, suffix, canonical, code) == ["RD001"]


@pytest.mark.parametrize(("suffix", "canonical", "code"), [
    ("py", PY, _py(PY_GUARDS[0], PY_GUARDS[2])),
    ("js", JS, _js(JS_GUARDS[0], JS_GUARDS[2])),
], ids=["py", "js"])
def test_a_missing_exit_is_drift(tmp_path, suffix, canonical, code):
    assert _rules(tmp_path, suffix, canonical, code) == ["RD002"]


@pytest.mark.parametrize(("suffix", "canonical", "code"), [
    ("py", PY, _py(PY_GUARDS[0], ("o.total < 100", "return True"), PY_GUARDS[2])),
    ("js", JS, _js(JS_GUARDS[0], ("o.total < 100", "return true;"), JS_GUARDS[2])),
    ("py", PY, _py(PY_GUARDS[0], ("o.total < 100", "return handle(o)"), PY_GUARDS[2])),
    ("js", JS, _js(JS_GUARDS[0], ("o.total < 100", "return handle(o);"), JS_GUARDS[2])),
    ("py", PY, _py(*PY_GUARDS, last='    return "held"\n')),
    ("js", JS, _js(*JS_GUARDS, last='  return "held";\n')),
], ids=["py-early-accept", "js-early-accept", "py-early-work", "js-early-work", "py-no-success", "js-no-success"])
def test_branches_that_are_not_all_refusals_are_not_joined(tmp_path, suffix, canonical, code):
    assert "RD001" not in _rules(tmp_path, suffix, canonical, code)


def test_a_chain_does_not_report_itself(tmp_path):
    assert _rules(tmp_path, "py", _py(*PY_GUARDS), "def other(o):\n    return o.name\n") == []


@pytest.mark.parametrize(("suffix", "canonical", "code"), [
    ("py", "def paid(o):\n    return o.paid and not o.hold\n",
     _py(("not o.paid or o.hold", "return False"), ("o.total < 1", 'return "low"'))),
    ("js", "export function paid(o) { return o.paid && !o.hold; }\n",
     _js(("!o.paid || o.hold", "return false;"), ("o.total < 1", 'return "low";'))),
], ids=["py", "js"])
def test_a_single_exit_inside_a_chain_is_still_compared(tmp_path, suffix, canonical, code):
    assert _rules(tmp_path, suffix, canonical, code) == ["RD001"]


@pytest.mark.parametrize(("suffix", "code"), [
    ("py", _py(("o.skip", "return"), ("not o.names", "report(o)\n        return"), last="    work(o)\n")),
    ("js", _js(("o.skip", "return;"), ("!o.names", "{ report(o); return; }"), last="  work(o);\n")),
], ids=["py", "js"])
def test_work_before_a_bare_return_is_not_a_refusal(suffix, code):
    language = {"py": "python", "js": "javascript"}[suffix]
    source = code.encode()
    fragments = adapters.extract(language, f"a.{suffix}", parse(language, source), source)

    assert not [f.text for f in fragments if "skip" in f.text and "names" in f.text]


def test_a_chain_equal_to_one_of_its_exits_is_listed_once(tmp_path):
    code = ("def check(o, mode):\n    if mode.unix:\n"
            "        if o is None:\n            raise ValueError(\"none\")\n"
            "        if o.kind != \"k\":\n            raise ValueError(\"kind\")\n        save(o)\n")
    (tmp_path / "a.py").write_text(code, encoding="utf-8")
    (tmp_path / "b.py").write_text(code.replace("check", "verify"), encoding="utf-8")
    findings = pipeline.run(tmp_path, config.load(tmp_path)).findings

    assert findings
    for finding in findings:
        assert len(finding.locations) == len({(c.loc, c.span) for c in finding.locations})


@pytest.mark.parametrize(("suffix", "code"), [("py", _py(*PY_GUARDS)), ("js", _js(*JS_GUARDS))], ids=["py", "js"])
def test_chains_with_different_answers_are_not_rewritten_into_one_branch(tmp_path, suffix, code):
    (tmp_path / f"a.{suffix}").write_text(code, encoding="utf-8")
    (tmp_path / f"b.{suffix}").write_text(code.replace("check", "verify"), encoding="utf-8")
    report = pipeline.run(tmp_path, config.load(tmp_path))
    [finding] = [f for f in report.findings if f.rule == "RD001"]

    advice = recommend_finding(finding, root=tmp_path, verify=False)

    assert advice.unified_diff == ""
    assert "answer differently" in advice.advisory_note


def test_a_chain_in_an_anonymous_callback_is_not_compared_with_its_own_guards(tmp_path):
    code = ("export function wire(input) {\n  input.on(\"keydown\", (ev) => {\n"
            "    if (ev.key !== \"Enter\" || ev.shiftKey || ev.isComposing) return;\n"
            "    if (!matchMedia(\"(pointer: fine)\").matches) return;\n    send();\n  });\n}\n")
    (tmp_path / "a.js").write_text(code, encoding="utf-8")

    assert pipeline.run(tmp_path, config.load(tmp_path)).findings == []
