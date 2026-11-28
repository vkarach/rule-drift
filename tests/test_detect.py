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
