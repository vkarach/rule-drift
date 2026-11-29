"""Unit & acceptance tests for ruledrift.detect and ruledrift.hints.

Covers Acceptance Cases 1, 2, 3, 4, 5, 7, 9 (determinism), 10, 11, 13, 16, 17,
plus positional `min_terms`, `Fragment` locations, and `risk.for_rule` delegation.
"""

from dataclasses import asdict
import json

from ruledrift import risk
from ruledrift.detect import detect
from ruledrift.hints import build_hint
from ruledrift.model import Fragment, Location, Report
from ruledrift.report.json_report import to_json
from ruledrift.report.text_report import to_text

try:
    from tests.fixtures.fragments import PATCH_B, READY_NOT_HOLD
except ModuleNotFoundError:
    from fixtures.fragments import PATCH_B, READY_NOT_HOLD


def _frag(
    file: str,
    line: int,
    symbol: str,
    tree: tuple,
    *,
    form: str = "accept",
    lang: str = "python",
    bindings: tuple = (("$0", "o"),),
) -> Fragment:
    return Fragment(
        language=lang,
        loc=Location(file, line, line),
        span=(line * 10, line * 10 + 20),
        symbol=symbol,
        form=form,  # type: ignore[arg-type]
        tree=tree,
        bindings=bindings,
        text="",
    )


def test_case1_single_rule_low_risk():
    findings = detect([_frag("dispatch.py", 5, "can_dispatch", READY_NOT_HOLD)])
    assert findings == []
    assert risk.overall(findings) == "LOW"


def test_case2_patch_b_fixture_three_copies_medium_rd001_and_report_compat():
    findings = detect(PATCH_B, 2)
    assert len(findings) == 1
    f = findings[0]
    assert f.rule == "RD001"
    assert f.risk == "MEDIUM"
    assert len(f.locations) == 3
    assert all(isinstance(loc, Fragment) for loc in f.locations)
    assert f.edits_required == 3
    assert f.difference == ()
    assert "portal, api and batch" in f.hint
    assert risk.overall(findings) == "MEDIUM"

    # End-to-end compatibility with Dev D's text_report and json_report!
    rep = Report("0.1.0", "0" * 64, "1" * 64, risk.overall(findings), findings)
    assert all(loc in to_text(rep) for loc in ("dispatch.py:4", "dispatch.py:5", "dispatch.py:6"))  # every copy, one per line
    assert '"rule": "RD001"' in to_json(rep)


def test_positional_min_terms_filters_short_rules():
    # Patch B has 2 terms; requiring min_terms=3 must filter it out
    assert detect(PATCH_B, 3) == []
    assert len(detect(PATCH_B, 2)) == 1


def test_case3_label_added_to_two_of_three_copies_high_rd002():
    with_label = (
        "and",
        ("attr", "$0", "ready"),
        ("not", ("attr", "$0", "hold")),
        ("attr", "$0", "label"),
    )
    frags = [
        _frag("portal.js", 4, "portal", with_label, lang="javascript"),
        _frag("api.js", 4, "api", with_label, lang="javascript"),
        _frag("batch.js", 4, "batch", READY_NOT_HOLD, lang="javascript"),
    ]
    findings = detect(frags)
    assert len(findings) == 1
    f = findings[0]
    assert f.rule == "RD002"
    assert f.risk == "HIGH"
    assert f.edits_required == 3
    assert f.difference[0] == "missing term: label (absent in batch.js:4; present in 2 of 3 copies)"
    assert f.difference[1].startswith("witness: ")
    assert "witness" not in f.hint
    assert len(f.hint) < 90
    assert "batch.js:4" in f.hint
    assert risk.overall(findings) == "HIGH"


def test_case5_opposite_polarity_not_grouped():
    f1 = _frag("a.js", 1, "allow", READY_NOT_HOLD, lang="javascript")
    f2 = _frag(
        "b.js",
        1,
        "held",
        ("and", ("attr", "$0", "ready"), ("attr", "$0", "hold")),
        lang="javascript",
    )
    assert detect([f1, f2]) == []


def test_case10_guard_ifs_and_inline_grouped():
    inline = _frag("portal.py", 2, "portal", READY_NOT_HOLD)
    guard = _frag(
        "api.py",
        10,
        "api",
        ("or", ("not", ("attr", "req", "ready")), ("attr", "req", "hold")),
        form="reject",
        bindings=(("$0", "req"),),
    )
    findings = detect([inline, guard])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"
    assert findings[0].risk == "MEDIUM"
    assert findings[0].edits_required == 2


def test_case11_comparison_drift_with_directional_counterexample():
    c1 = ("and", ("attr", "$0", "paid"), ("cmp", ">", ("attr", "$0", "amount"), 0))
    c2 = ("and", ("attr", "$0", "paid"), ("cmp", ">=", ("attr", "$0", "amount"), 1))
    findings = detect([
        _frag("portal.py", 4, "portal", c1),
        _frag("batch.py", 9, "batch", c2),
    ])
    assert len(findings) == 1
    f = findings[0]
    assert f.rule == "RD002"
    assert f.risk == "HIGH"
    assert f.difference[0] == "comparison differs: amount > 0 (portal.py:4) vs amount >= 1 (batch.py:9)"
    assert "amount = 0.5" in f.difference[1]
    assert "satisfies 'amount > 0', fails 'amount >= 1'" in f.difference[1]
    assert "witness" not in f.hint
    assert len(f.hint) < 100


def test_case11_boundary_gte_vs_gt_exact_integer_witness():
    c1 = ("and", ("attr", "$0", "active"), (">=", ("attr", "$0", "tenure"), 30))
    c2 = ("and", ("attr", "$0", "active"), (">", ("attr", "$0", "tenure"), 30))
    findings = detect([
        _frag("web.py", 1, "web", c1),
        _frag("api.py", 1, "api", c2),
    ])
    assert len(findings) == 1
    assert any("tenure = 30" in d for d in findings[0].difference)


def test_case13_repeated_existence_check_not_reported():
    ex = ("and", "$0", ("attr", "$0", "active"))
    assert detect([_frag("a.js", 1, "f1", ex), _frag("b.js", 2, "f2", ex)]) == []


def test_detect_never_assigns_rd003_and_hint_names_existing_location_for_pipeline():
    existing = _frag("portal.py", 12, "portal", READY_NOT_HOLD)
    added = _frag("new_batch.py", 4, "batch", READY_NOT_HOLD)
    findings = detect([existing, added])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"
    assert findings[0].introduced_by_patch is False

    # Pipeline can call build_hint with touched_mask when upgrading a finding to RD003 (Case 16)
    hint = build_hint("RD003", [existing, added], (), touched_mask=[False, True])
    assert "portal.py:12" in hint
    assert "new_batch.py:4" in hint


def test_case17_ignore_list_marks_ignored_and_lowers_overall_risk():
    findings = detect(PATCH_B)
    fid = findings[0].id

    ignored_findings = detect(PATCH_B, ignored_ids={fid})
    assert ignored_findings[0].ignored is True
    assert risk.overall(ignored_findings) == "LOW"


def test_case9_order_invariance_and_json_serializable():
    with_label = (
        "and",
        ("attr", "x", "ready"),
        ("not", ("attr", "x", "hold")),
        ("attr", "x", "label"),
    )
    frags = [
        _frag("z_batch.js", 9, "batch", READY_NOT_HOLD, lang="javascript"),
        _frag("a_portal.js", 2, "portal", with_label, lang="javascript"),
        _frag("m_api.js", 5, "api", with_label, lang="javascript"),
    ]
    r1 = json.dumps([asdict(f) for f in detect(frags)], sort_keys=True)
    r2 = json.dumps([asdict(f) for f in detect(list(reversed(frags)))], sort_keys=True)
    assert r1 == r2


def test_delegates_to_risk_for_rule_when_present(monkeypatch):
    monkeypatch.setattr(risk, "for_rule", lambda r: "HIGH" if r == "RD001" else "LOW", raising=False)
    findings = detect(PATCH_B)
    assert findings[0].risk == "HIGH"


def test_rd002_extra_term_on_second_object_aligns_variables():
    # Exact bug report:
    # Copy 1: rx.left > 0 and rx.days < 30 and patient.consent  (`patient=$0, rx=$1`)
    # Copy 2: rx.left > 0 and rx.days < 30                      (`rx=$0`)
    with_consent = (
        "and",
        ("cmp", ">", ("attr", "rx", "left"), 0),
        ("cmp", "<", ("attr", "rx", "days"), 30),
        ("attr", "patient", "consent"),
    )
    without_consent = (
        "and",
        ("cmp", ">", ("attr", "rx", "left"), 0),
        ("cmp", "<", ("attr", "rx", "days"), 30),
    )
    f1 = _frag("portal.py", 4, "portal", with_consent, bindings=(("$0", "rx"), ("$1", "patient")))
    f2 = _frag("batch.py", 9, "batch", without_consent, bindings=(("$0", "rx"),))

    findings = detect([f1, f2])
    assert len(findings) == 1
    f = findings[0]
    assert f.rule == "RD002"
    assert f.risk == "HIGH"
    assert f.edits_required == 2
    assert f.difference[0] == "missing term: consent (absent in batch.py:9; present in 1 of 2 copies)"
    assert f.difference[1].startswith("witness: ")
    assert "consent=false" in f.difference[1]
    assert "batch.py:9" in f.hint


def test_disjoint_string_equality_cases_are_not_rd002_drift():
    # Separate dispatch cases (`type == "git"` vs `type == "tag"`) must not trigger RD002 HIGH.
    git_case = ("and", ("attr", "$0", "valid"), ("cmp", "==", ("attr", "$0", "type"), ("lit", "str", "git")))
    tag_case = ("and", ("attr", "$0", "valid"), ("cmp", "==", ("attr", "$0", "type"), ("lit", "str", "tag")))
    assert detect([_frag("git.js", 4, "isGit", git_case, lang="javascript"), _frag("tag.js", 4, "isTag", tag_case, lang="javascript")]) == []


def test_changed_string_value_in_a_copied_rule_is_drift():
    from ruledrift import adapters
    from ruledrift.parsing import parse

    src = (
        b'function checkout(o) { return o.items >= 3 && o.coupon === "SAVE10" && o.region === "US"; }\n'
        b'function promo(o) { return o.region === "US" && o.coupon === "SAVE20" && o.items >= 3; }\n'
    )
    findings = detect(adapters.extract("javascript", "promo.js", parse("javascript", src), src))
    assert [f.rule for f in findings] == ["RD002"]
    assert "SAVE10" in findings[0].difference[0] and "SAVE20" in findings[0].difference[0]


def test_hints_disambiguate_identical_symbol_names_and_complex_missing_terms():
    f1 = _frag("adapters/javascript.py", 102, "_guard", READY_NOT_HOLD)
    f2 = _frag("adapters/python.py", 105, "_guard", READY_NOT_HOLD)
    h_dup = build_hint("RD001", [f1, f2], ())
    assert "_guard and _guard" not in h_dup
    assert "adapters/javascript.py:102 (_guard)" in h_dup
    assert "adapters/python.py:105 (_guard)" in h_dup

    complex_diff = (
        "missing term: parent.type == 'statement_block' || parent.type == 'switch_case' "
        "(absent in adapters/python.py:105; present in 1 of 2 copies)",
    )
    h_drift = build_hint("RD002", [f1, f2], complex_diff)
    assert "adapters/python.py:105" in h_drift
    assert "_guard and _guard" not in h_drift


def test_js_null_and_undefined_equivalence_via_prover():
    # `o.value !== null && o.value !== undefined && o.ready` === `o.value != null && o.ready`
    explicit = (
        "and",
        ("not", ("null_test", "strict", ("attr", "$0", "value"))),
        ("cmp", "!=", ("attr", "$0", "value"), ("expr", "undefined")),
        ("attr", "$0", "ready"),
    )
    nullish = (
        "and",
        ("not", ("null_test", "nullish", ("attr", "$0", "value"))),
        ("attr", "$0", "ready"),
    )
    findings = detect([
        _frag("a.js", 1, "checkA", explicit, lang="javascript"),
        _frag("b.js", 1, "checkB", nullish, lang="javascript"),
    ])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"


def test_npm_subscript_names_hex_literals_and_negated_arithmetic_end_to_end():
    from ruledrift import adapters
    from ruledrift.parsing import parse

    # 1. Subscript placeholders like client[kNeedDrain] and req[kStrictContentLength] must show local names
    js_src = (
        "function sendA(client, req) {\n"
        "  return !client[kNeedDrain] && req[kStrictContentLength] && req.ready;\n"
        "}\n"
        "function sendB(client, req) {\n"
        "  return req[kStrictContentLength] && req.ready;\n"
        "}\n"
    ).encode("utf-8")
    frags = adapters.extract("javascript", "client.js", parse("javascript", js_src), js_src)
    findings = detect(frags)
    assert len(findings) == 1
    joined = "\n".join(findings[0].difference)
    assert "$(" not in joined and "$0" not in joined and "$1" not in joined
    assert "client[kNeedDrain]" in joined
    assert "req[kStrictContentLength]" in joined

    # 2. Hex literal in source renders as hex (0x22) in difference & witness, while 0x22 === 34 stays RD001
    hex_drift_src = (
        "function a(ch, ready) { return ready && ch !== 0x22 && ch !== 0x0a; }\n"
        "function b(ch, ready) { return ready && ch !== 0x0a; }\n"
    ).encode("utf-8")
    hex_frags = adapters.extract("javascript", "parse.js", parse("javascript", hex_drift_src), hex_drift_src)
    hex_findings = detect(hex_frags)
    assert len(hex_findings) == 1
    hex_out = "\n".join(hex_findings[0].difference)
    assert "0x22" in hex_out
    assert "34" not in hex_out
    assert "$0" not in hex_out

    hex_eq_src = (
        "function a(ch, ready) { return ready && ch !== 0x22; }\n"
        "function b(ch, ready) { return ready && ch !== 34; }\n"
    ).encode("utf-8")
    eq_frags = adapters.extract("javascript", "eq.js", parse("javascript", hex_eq_src), hex_eq_src)
    assert [f.rule for f in detect(eq_frags)] == ["RD001"]

    # 3. Negated arithmetic expression keeps parentheses in difference & prover diff_formula
    arith_src = (
        "function a(x, y) { return x.ready && y.open && !(x.i - y.i); }\n"
        "function b(x, y) { return x.ready && y.open; }\n"
    ).encode("utf-8")
    arith_frags = adapters.extract("javascript", "arith.js", parse("javascript", arith_src), arith_src)
    arith_findings = detect(arith_frags)
    assert len(arith_findings) == 1
    assert "!(x.i - y.i)" in arith_findings[0].difference[0]
    assert "!x.i - y.i" not in arith_findings[0].difference[0]


def test_npm_disjoint_numeric_stop_chars_and_ranges_are_not_rd002():
    from ruledrift import adapters
    from ruledrift.parsing import parse

    # undici formdata-parser.js pattern: different stop-character codes 0x3a vs 0x22 (with or without shared 0x0d)
    stop_src = (
        "function scanColon(ch, pos, len) { return pos < len && ch !== 0x3a; }\n"
        "function scanQuote(ch, pos, len) { return pos < len && ch !== 0x22; }\n"
    ).encode("utf-8")
    assert detect(adapters.extract("javascript", "formdata.js", parse("javascript", stop_src), stop_src)) == []

    stop_shared_cr = (
        "function scanColon(ch, pos, len) { return pos < len && ch !== 0x0d && ch !== 0x3a; }\n"
        "function scanQuote(ch, pos, len) { return pos < len && ch !== 0x0d && ch !== 0x22; }\n"
    ).encode("utf-8")
    assert detect(adapters.extract("javascript", "formdata2.js", parse("javascript", stop_shared_cr), stop_shared_cr)) == []

    # undici core/util.js vs cookies/util.js pattern: completely different char ranges / exclusions
    range_src = (
        "function isHeader(c, ok) { return ok && c >= 0x20 && c <= 0x7e && c !== 0x09; }\n"
        "function isCookie(c, ok) { return ok && c >= 0x21 && c <= 0x7e && c !== 0x22 && c !== 0x2c; }\n"
    ).encode("utf-8")
    assert detect(adapters.extract("javascript", "util.js", parse("javascript", range_src), range_src)) == []

    pure_ranges_src = (
        "function isVisible(c, ok) { return ok && c >= 0x20 && c <= 0x7e; }\n"
        "function isDigit(c, ok) { return ok && c >= 0x30 && c <= 0x39; }\n"
    ).encode("utf-8")
    assert detect(adapters.extract("javascript", "ranges.js", parse("javascript", pure_ranges_src), pure_ranges_src)) == []

    # Real shared-endpoint range drift MUST still be caught as RD002 HIGH!
    real_range_drift = (
        "function web(u) { return u.active && u.age >= 18 && u.age <= 65; }\n"
        "function api(u) { return u.active && u.age >= 21 && u.age <= 65; }\n"
    ).encode("utf-8")
    assert [f.rule for f in detect(adapters.extract("javascript", "age.js", parse("javascript", real_range_drift), real_range_drift))] == ["RD002"]


def test_same_named_methods_of_different_classes_are_compared(tmp_path):
    from ruledrift.cli import main

    (tmp_path / "a.py").write_text(
        "class Portal:\n    def can(self, a):\n        return a.active and not a.fraud and a.days >= 30\n"
        "class Api:\n    def can(self, a):\n        return a.active and not a.fraud and a.days > 30\n",
        encoding="utf-8")
    (tmp_path / "b.js").write_text(
        "class Portal { can(a) { return a.on && !a.hold && a.days >= 30; } }\n"
        "class Api { can(a) { return a.on && !a.hold && a.days > 30; } }\n",
        encoding="utf-8")
    import json
    assert main(["check", str(tmp_path), "--out", str(tmp_path / "out")]) == 1
    findings = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))["findings"]
    symbols = sorted(loc["symbol"] for f in findings if f["rule"] == "RD002" for loc in f["locations"])
    assert symbols == ["Api.can", "Api.can", "Portal.can", "Portal.can"]


def test_a_continue_guard_in_a_loop_is_a_copy_of_the_rule(tmp_path):
    import json

    from ruledrift.cli import main

    (tmp_path / "a.py").write_text(
        "def portal(xs):\n    out = []\n    for a in xs:\n"
        "        if not a.active or a.fraud or a.days < 30:\n            continue\n"
        "        out.append(a)\n    return out\n"
        "def api(a):\n    return a.active and not a.fraud and a.days > 30\n", encoding="utf-8")
    (tmp_path / "b.js").write_text(
        "function portal(xs) { const out = []; for (const a of xs) {\n"
        "  if (!a.on || a.hold || a.days < 30) continue;\n  out.push(a); } return out; }\n"
        "const api = (a) => a.on && !a.hold && a.days > 30;\n", encoding="utf-8")
    assert main(["check", str(tmp_path), "--out", str(tmp_path / "out")]) == 1
    findings = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))["findings"]
    assert sorted(loc["loc"]["file"] for f in findings if f["rule"] == "RD002" for loc in f["locations"]) == [
        "a.py", "a.py", "b.js", "b.js"]


def _risks(folder, files):
    from ruledrift import config, pipeline

    folder.mkdir()
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    return [(f.rule, f.risk) for f in pipeline.run(folder, config.Config()).findings]


def test_lone_two_term_copies_with_a_negated_field_or_swapped_connective_are_reported_low(tmp_path):
    # one copy in each file, nothing to outvote the odd one: visible, but not blocking
    assert _risks(tmp_path / "neg", {
        "a.py": "def a(o):\n    return o.verified and o.balance > 0\n",
        "b.py": "def b(o):\n    return not o.verified and o.balance > 0\n",
    }) == [("RD002", "LOW")]
    assert _risks(tmp_path / "or_swap", {
        "a.js": "export const a = o => o.verified && o.balance > 0;\n",
        "b.js": "export const b = o => o.verified || o.balance > 0;\n",
    }) == [("RD002", "LOW")]
    # the same shape is often two separate rules
    assert _risks(tmp_path / "rules", {
        "a.py": "def show_banner(u):\n    return u.trial and u.days_left < 3\n",
        "b.py": "def send_reminder(u):\n    return not u.trial and u.days_left < 3\n",
    }) == [("RD002", "LOW")]


def test_drift_next_to_a_type_check_or_local_flag_still_blocks(tmp_path):
    cases = {
        "isinstance": ("def a(o):\n    return isinstance(o, Order) and o.paid and o.total > 100\n",
                       "def b(o):\n    return isinstance(o, Order) and o.paid and o.total >= 100\n"),
        "flag": ("def a(o, enabled):\n    return enabled and o.paid and o.country == 'DE'\n",
                 "def b(o, enabled):\n    return enabled and o.paid\n"),
        "len": ("def a(c):\n    return len(c.items) > 0 and c.user.verified and not c.user.banned\n",
                "def b(c):\n    return len(c.items) > 0 and c.user.verified\n"),
    }
    for name, (a, b) in cases.items():
        assert _risks(tmp_path / name, {"a.py": a, "b.py": b}) == [("RD002", "HIGH")], name
    assert _risks(tmp_path / "typeof", {
        "a.js": "export function a(o) { return typeof o.total === 'number' && o.paid && o.total > 100; }\n",
        "b.js": "export function b(o) { return typeof o.total === 'number' && o.paid && o.total >= 100; }\n",
    }) == [("RD002", "HIGH")]


def test_copies_that_differ_only_in_a_type_check_are_low(tmp_path):
    assert _risks(tmp_path / "isinstance", {
        "a.py": "def a(o):\n    return isinstance(o, Order) and o.paid and o.total > 100\n",
        "b.py": "def b(o):\n    return o.paid and o.total > 100\n",
    }) == [("RD002", "LOW")]


def test_a_missing_term_with_another_string_case_is_not_a_moved_bound(tmp_path):
    # `kind == 'a'` vs `kind != 'b'` are separate cases, unlike `tenure >= 30` vs `tenure > 30`
    risks = _risks(tmp_path / "cases", {
        "a.py": "def a(o):\n    return o.ready and o.paid and o.kind == 'a' and o.vip\n",
        "b.py": "def b(o):\n    return o.ready and o.paid and o.kind != 'b'\n",
    })
    assert ("RD002", "HIGH") not in risks


def test_combined_missing_term_and_boundary_drift(tmp_path):
    from ruledrift import config, pipeline

    (tmp_path / "portal.ts").write_text(
        "export function portal(u: any): boolean { return u.active && !u.fraud && u.tenure >= 30 && u.kyc; }\n",
        encoding="utf-8",
    )
    (tmp_path / "api.ts").write_text(
        "export function api(u: any): boolean { return u.active && !u.fraud && u.tenure > 30; }\n",
        encoding="utf-8",
    )
    findings = pipeline.run(tmp_path, config.Config()).findings
    assert [f.rule for f in findings] == ["RD002"]
    assert findings[0].risk == "HIGH"
    assert any("kyc" in d and "tenure" in d for d in findings[0].difference)


def test_elif_case_refinement_and_js_type_checks_do_not_block(tmp_path):
    from ruledrift import config, pipeline

    # pathspec-style elif refinement: `seg != '**' and seg == '*'` vs `seg != '**' and i == end`
    d1 = tmp_path / "elif_case"
    d1.mkdir()
    (d1 / "a.py").write_text(
        "def a(seg, i, end):\n    if seg == '**': return 0\n    elif seg == '*' and i == end: return 1\n    return 2\n",
        encoding="utf-8",
    )
    (d1 / "b.py").write_text(
        "def b(seg, i, end):\n    if seg == '**': return 0\n    elif i == end: return 1\n    return 2\n",
        encoding="utf-8",
    )
    assert [f.rule for f in pipeline.run(d1, config.Config()).findings if f.risk != "LOW"] == []

    # zod-style JS type checks: `!Array.isArray(x)` vs `typeof x === 'object'` -> not blocking
    d2 = tmp_path / "js_type"
    d2.mkdir()
    (d2 / "a.js").write_text("export function a(x) { return !Array.isArray(x) && typeof x === 'object'; }\n", encoding="utf-8")
    (d2 / "b.js").write_text("export function b(y) { return !Array.isArray(y) && typeof y === 'object'; }\n", encoding="utf-8")
    assert all(f.risk == "LOW" for f in pipeline.run(d2, config.Config()).findings)
