"""End-to-end & branch-coverage tests for `ruledrift.recommend`."""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import pytest

from ruledrift import config as config_mod
from ruledrift import pipeline
from ruledrift.model import Finding, Fragment, Location
from ruledrift.recommend import (
    VariantOption,
    VerificationProof,
    _choose_shared_module_relpath,
    _coalesce_membership,
    _first_attr_name,
    _format_helper_definition,
    _import_statement_for,
    emit_code_expr,
    infer_helper_name,
    main,
    recommend_finding,
    recommend_report,
    to_recommend_json,
    to_recommend_text,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize(
    ("rel", "expected_helper"),
    [
        ("patch_b", "can_dispatch"),
        ("patch_b_js", "canDispatch"),
        ("drift", "can_dispatch"),
        ("drift_js", "canDispatch"),
        ("registration", "can_register"),
    ],
)
def test_all_single_file_examples_produce_verified_zero_finding_patches(rel: str, expected_helper: str) -> None:
    target = EXAMPLES / rel
    cfg = config_mod.load(target)
    report = pipeline.run(target, cfg)
    recs = recommend_report(report, root=target, cfg=cfg, verify=True)

    assert len(recs) == 1
    rec = recs[0]
    assert rec.helper_name == expected_helper
    assert rec.unified_diff
    assert rec.proof is not None
    assert rec.proof.verified is True
    assert rec.proof.after_risk == "LOW"
    assert rec.proof.after_findings == 0
    assert rec.proof.after_edits == 1


def test_telecom_roaming_patch_b_medoid_consensus_collapses_guards_and_passes_pytest() -> None:
    target = EXAMPLES / "telecom_roaming" / "patch_b"
    cfg = config_mod.load(target)
    report = pipeline.run(target, cfg)
    py_exe = Path(sys.executable).as_posix()
    recs = recommend_report(
        report,
        root=target,
        cfg=cfg,
        verify=True,
        test_command=f'"{py_exe}" -m pytest -q tests/test_roaming.py',
    )

    assert len(recs) == 1
    rec = recs[0]
    assert rec.rule == "RD002"
    assert rec.helper_name == "can_activate"
    assert rec.helper_file == "shared_rules.py"
    # Semantic Medoid Consensus selects portal.py:7 (the gold-standard rule!)
    assert len(rec.variants) == 3
    assert rec.variants[0].copies == ("portal.py:7",)
    assert "tenure_days >= 30" in rec.variants[0].expression
    assert "'DE'" in rec.variants[0].expression
    # Sandbox proof: BLOCKED (HIGH, 3 edits) -> PASSED (LOW, 1 edit), pytest PASS, witness FAIL -> PASS!
    assert rec.proof is not None
    assert rec.proof.verified is True
    assert (rec.proof.before_risk, rec.proof.after_risk) == ("HIGH", "LOW")
    assert (rec.proof.before_edits, rec.proof.after_edits) == (3, 1)
    assert rec.proof.tests_status == "PASS"
    assert rec.proof.witness_before == "FAIL"
    assert rec.proof.witness_after == "PASS"
    assert "--- /dev/null\n+++ b/shared_rules.py" in rec.unified_diff


def test_cli_main_text_json_patch_files_and_clean_project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1. Clean project (patch_a) -> 0 active problems
    out_clean = tmp_path / "clean_out"
    assert main([str(EXAMPLES / "patch_a"), "--out", str(out_clean)]) == 0
    clean_stdout = capsys.readouterr().out
    assert "NO FIXES NEEDED" in clean_stdout
    assert json.loads((out_clean / "recommendations.json").read_text(encoding="utf-8")) == []

    # 2. Drifted project (drift) -> writes recommendations.json, recommendations.patch, witness test
    out_drift = tmp_path / "drift_out"
    assert main([str(EXAMPLES / "drift"), "--out", str(out_drift)]) == 0
    drift_stdout = capsys.readouterr().out
    assert "VERIFIED FIXES" in drift_stdout
    assert "consensus" in drift_stdout
    assert "outlier" in drift_stdout
    assert "proof" in drift_stdout
    assert (out_drift / "recommendations.patch").is_file()
    data = json.loads((out_drift / "recommendations.json").read_text(encoding="utf-8"))
    assert len(data) == 1 and data[0]["proof"]["verified"] is True
    assert (out_drift / data[0]["witness_test_file"]).is_file()

    # 3. JSON stdout format + --no-verify on a single file
    out_json = tmp_path / "json_out"
    assert main([str(EXAMPLES / "patch_b" / "dispatch.py"), "--format", "json", "--no-verify", "--out", str(out_json)]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed[0]["proof"] is None

    # 4. Missing path -> exit 2 + NOT CHECKED
    assert main([str(tmp_path / "missing_dir"), "--out", str(tmp_path / "err_out")]) == 2
    assert "NOT CHECKED" in capsys.readouterr().err


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_module_entrypoint_help(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["recommend", "--help"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("ruledrift.recommend", run_name="__main__")
    assert exc.value.code == 0
    assert "--test-cmd" in capsys.readouterr().out


def test_multi_file_js_esm_and_cjs_and_js_reject_guards(tmp_path: Path) -> None:
    # 1. Multi-file ESM JS with reject guard group + arrow function + existing shared_rules.js collision
    esm_dir = tmp_path / "esm_proj"
    esm_dir.mkdir()
    (esm_dir / "shared_rules.js").write_text("// already exists\nexport const x = 1;\n", encoding="utf-8")
    (esm_dir / "portal.js").write_text(
        '// header\nimport { fmt } from "./fmt.js";\nexport const portalCheck = (order, user) => order.ready && !user.blocked;\n',
        encoding="utf-8",
    )
    (esm_dir / "api.js").write_text(
        "export function apiCheck(req, account) {\n"
        "  if (!req.ready) return false;\n"
        "  if (account.blocked) return false;\n"
        "  return true;\n"
        "}\n",
        encoding="utf-8",
    )
    cfg = config_mod.load(esm_dir)
    rep = pipeline.run(esm_dir, cfg)
    recs = recommend_report(rep, root=esm_dir, cfg=cfg, verify=True)
    assert len(recs) == 1
    assert recs[0].helper_file == "shared_rules_2.js"
    assert "export function" in recs[0].helper_code
    assert recs[0].proof is not None and recs[0].proof.verified is True

    # 2. Multi-file CommonJS
    cjs_dir = tmp_path / "cjs_proj"
    cjs_dir.mkdir()
    (cjs_dir / "a.js").write_text("const a = o => o.ready && !o.hold;\nmodule.exports = { a };\n", encoding="utf-8")
    (cjs_dir / "b.js").write_text("const b = r => r.ready && !r.hold;\nmodule.exports = { b };\n", encoding="utf-8")
    rep_cjs = pipeline.run(cjs_dir, config_mod.load(cjs_dir))
    recs_cjs = recommend_report(rep_cjs, root=cjs_dir, cfg=config_mod.load(cjs_dir), verify=True)
    assert len(recs_cjs) == 1
    assert "module.exports" in recs_cjs[0].helper_code
    assert 'require("./shared_rules")' in recs_cjs[0].unified_diff
    assert recs_cjs[0].proof is not None and recs_cjs[0].proof.verified is True


@pytest.mark.parametrize(
    ("tree", "lang", "expected"),
    [
        (("lit", "null", None), "python", "None"),
        (("lit", "null", None), "javascript", "null"),
        (("lit", "undefined", None), "javascript", "undefined"),
        (("lit", "undefined", None), "python", None),
        (("lit", "bool", True), "python", "True"),
        (("lit", "bool", False), "javascript", "false"),
        (("sym", "GLOBAL_FLAG"), "python", "GLOBAL_FLAG"),
        (("opaque", "typeof x"), "javascript", None),
        (("destructured", "p.x", ("var", "$0")), "javascript", None),
        (("subscript", ("var", "$0"), ("lit", "str", "k")), "python", "o['k']"),
        (("optional_subscript", ("var", "$0"), ("lit", "int", 0)), "javascript", "o?.[0]"),
        (("call", "check", ("var", "$0"), ("keyword", "strict", ("lit", "bool", True))), "python", "check(o, strict=True)"),
        (("optional_call", ("attr", ("var", "$0"), "fn"), ("lit", "int", 1)), "javascript", "o.fn?.(1)"),
        (("null_test", "identity", ("var", "$0")), "python", "o is None"),
        (("null_test", "nullish", ("var", "$0")), "javascript", "o == null"),
        (("null_test", "strict", ("var", "$0")), "javascript", "o === null"),
        (("not", ("null_test", "identity", ("var", "$0"))), "python", "o is not None"),
        (("not", ("null_test", "nullish", ("var", "$0"))), "javascript", "o != null"),
        (("not", ("null_test", "strict", ("var", "$0"))), "javascript", "o !== null"),
        (("cmp", ">", ("add", ("attr", ("var", "$0"), "a"), ("attr", ("var", "$0"), "b")), ("lit", "int", 5)), "python", "(o.a + o.b) > 5"),
        (("cmp", "<", ("sub", ("attr", ("var", "$0"), "a"), ("attr", ("var", "$0"), "b")), ("lit", "int", 0)), "javascript", "(o.a - o.b) < 0"),
        (("in", ("attr", ("var", "$0"), "x"), ("attr", ("var", "$0"), "allowed")), "python", "o.x in o.allowed"),
        (("in", ("attr", ("var", "$0"), "x"), ("attr", ("var", "$0"), "allowed")), "javascript", "o.allowed.includes(o.x)"),
        (("predicate", "instanceof", ("var", "$0"), ("sym", "Error")), "javascript", "(o instanceof Error)"),
        (("cmp", "==", ("attr", ("var", "$0"), "status"), ("lit", "str", "ok")), "javascript", "o.status === 'ok'"),
        (("cmp", "!=", ("attr", ("var", "$0"), "status"), ("lit", "str", "bad")), "javascript", "o.status !== 'bad'"),
        (
            ("and", ("cmp", "!=", ("attr", ("var", "$0"), "r"), ("lit", "str", "A")), ("cmp", "!=", ("attr", ("var", "$0"), "r"), ("lit", "str", "B"))),
            "python",
            "o.r not in ('A', 'B')",
        ),
        (
            ("or", ("cmp", "==", ("attr", ("var", "$0"), "r"), ("lit", "str", "A")), ("cmp", "==", ("attr", ("var", "$0"), "r"), ("lit", "str", "B"))),
            "javascript",
            "['A', 'B'].includes(o.r)",
        ),
        (
            ("and", ("cmp", "!=", ("attr", ("var", "$0"), "r"), ("lit", "str", "A")), ("cmp", "!=", ("attr", ("var", "$0"), "r"), ("lit", "str", "B"))),
            "javascript",
            "!['A', 'B'].includes(o.r)",
        ),
        (
            ("not", ("or", ("attr", ("var", "$0"), "a"), ("attr", ("var", "$0"), "b"))),
            "python",
            "not (o.a or o.b)",
        ),
        (
            ("and", ("attr", ("var", "$0"), "a"), ("or", ("attr", ("var", "$0"), "b"), ("attr", ("var", "$0"), "c"))),
            "javascript",
            "o.a && (o.b || o.c)",
        ),
        (("unknown_tag", ("var", "$0")), "python", None),
        ((), "python", None),
    ],
)
def test_emit_code_expr_forms(tree: tuple, lang: str, expected: str | None) -> None:
    assert emit_code_expr(tree, lang, {"$0": "o"}) == expected


def test_advisory_fallbacks_for_self_opaque_missing_binding_and_nested_guards(tmp_path: Path) -> None:
    # 1. Method receiver (`self`) -> advisory note, no unsafe module patch
    f_self_1 = Fragment(
        "python", Location("m.py", 2, 2), (10, 30), "m1", "accept",
        ("and", ("attr", "$0", "ready"), ("attr", "$1", "ok")), (("$0", "self"), ("$1", "other")), "self.ready and other.ok",
    )
    f_self_2 = Fragment(
        "python", Location("m.py", 5, 5), (50, 70), "m2", "accept",
        ("and", ("attr", "$0", "ready"), ("attr", "$1", "ok")), (("$0", "self"), ("$1", "other")), "self.ready and other.ok",
    )
    rec_self = recommend_finding(Finding("id_self", "RD001", "MEDIUM", (f_self_1, f_self_2)), verify=False)
    assert "method receiver" in rec_self.advisory_note
    assert rec_self.unified_diff == ""

    # 2. Opaque syntax -> advisory note with human fallback snippet
    f_op_1 = Fragment(
        "javascript", Location("app.js", 1, 1), (0, 10), "a", "accept",
        ("and", ("attr", "$0", "ok"), ("expr", "x instanceof Y")), (("$0", "o"),), "",
    )
    f_op_2 = Fragment(
        "javascript", Location("app.js", 2, 2), (20, 30), "b", "accept",
        ("and", ("attr", "$0", "ok"), ("expr", "x instanceof Y")), (("$0", "o"),), "",
    )
    rec_op = recommend_finding(Finding("id_op", "RD001", "MEDIUM", (f_op_1, f_op_2)), verify=False)
    assert "language-specific syntax" in rec_op.advisory_note

    # 3. Missing local binding in one copy (multi-object `rx` + `patient` vs `rx` only)
    f_two = Fragment(
        "python", Location("p.py", 1, 1), (0, 20), "portal", "accept",
        ("and", ("cmp", ">", ("attr", "$0", "left"), 0), ("cmp", "<", ("attr", "$0", "days"), 30), ("attr", "$1", "consent")),
        (("$0", "rx"), ("$1", "patient")), "",
    )
    f_one = Fragment(
        "python", Location("b.py", 1, 1), (0, 20), "batch", "accept",
        ("and", ("cmp", ">", ("attr", "$0", "left"), 0), ("cmp", "<", ("attr", "$0", "days"), 30)),
        (("$0", "rx"),), "",
    )
    rec_miss = recommend_finding(Finding("id_miss", "RD002", "HIGH", (f_two, f_two, f_one)), verify=False)
    assert "lacks a local binding" in rec_miss.advisory_note

    # 4. Outer-nested guard in real file -> safe advisory note instead of broken patch
    nested_dir = tmp_path / "nested"
    nested_dir.mkdir()
    (nested_dir / "g.py").write_text(
        "def f1(o):\n    if o.enabled:\n        if not o.ready or o.hold:\n            return False\n    return True\n\n"
        "def f2(o):\n    if o.enabled:\n        if not o.ready or o.hold:\n            return False\n    return True\n",
        encoding="utf-8",
    )
    rep_nested = pipeline.run(nested_dir, config_mod.load(nested_dir))
    recs_nested = recommend_report(rep_nested, root=nested_dir, cfg=config_mod.load(nested_dir), verify=True)
    assert len(recs_nested) == 1
    assert "outer branch context" in recs_nested[0].advisory_note
    assert "RECOMMENDATIONS" in to_recommend_text(recs_nested)

    # 5. Helper naming collision avoidance + attribute fallback + JSON/text rendering with failing test note
    name_collided = infer_helper_name([f_one, f_one], ("and", ("attr", ("var", "$0"), "ready"), ("attr", ("var", "$0"), "hold")), "python", {"b.py": "def is_ready(): pass\ndef can_ready(): pass\n"})
    assert name_collided == "can_ready_2"
    assert _first_attr_name(("call", "ok", ("var", "$0"))) is None
    assert _coalesce_membership("or", [("cmp", "==", ("var", "$0"), ("lit", "bool", True)), ("cmp", "==", ("var", "$0"), ("lit", "bool", False))]) is None
    assert _choose_shared_module_relpath(["sub/a.py", "sub/b.py"], "python") == "sub/shared_rules.py"
    assert _import_statement_for("a.py", "../outside.py", "fn", "python", False) == ""
    assert _format_helper_definition("fn", ["x"], "x.ok", "javascript", export_mode="none").startswith("function fn(x)")

    # 6. Failing test_command note in sandbox verification
    py_exe = Path(sys.executable).as_posix()
    rec_fail_cmd = recommend_report(
        pipeline.run(EXAMPLES / "patch_b", config_mod.load(EXAMPLES / "patch_b")),
        root=EXAMPLES / "patch_b",
        verify=True,
        test_command=f'"{py_exe}" -c "raise SystemExit(5)"',
    )
    txt = to_recommend_text(rec_fail_cmd, color=True)
    assert "exit code 5" in txt
    assert json.loads(to_recommend_json(rec_fail_cmd))[0]["proof"]["tests_status"] == "error"


def test_remaining_defensive_branches_and_edge_cases(tmp_path: Path) -> None:
    # 1. Helper naming fallback to "valid" + can_ prefix preservation + JS collision suffix
    f_no_attr = Fragment("javascript", Location("app.js", 1, 1), (0, 10), "", "accept", ("call", "ok", "$0"), (("$0", "o"),), "")
    assert infer_helper_name([f_no_attr, f_no_attr], ("call", "ok", ("var", "$0")), "javascript", {"app.js": "const canValid = 1;"}) == "canValid2"
    f_can_1 = Fragment("python", Location("a.py", 1, 1), (0, 10), "can_ship_portal", "accept", ("attr", "$0", "x"), (("$0", "o"),), "")
    f_can_2 = Fragment("python", Location("b.py", 1, 1), (0, 10), "can_ship_api", "accept", ("attr", "$0", "x"), (("$0", "o"),), "")
    assert infer_helper_name([f_can_1, f_can_2], ("attr", ("var", "$0"), "x"), "python") == "can_ship"
    assert _first_attr_name(()) is None

    # 2. _coalesce_membership negative branches
    assert _coalesce_membership("or", [("cmp", "==", ("var", "$0"), ("lit", "int", 1))]) is None
    assert _coalesce_membership("or", [("attr", ("var", "$0"), "a"), ("attr", ("var", "$0"), "b")]) is None
    assert _coalesce_membership("or", [("cmp", "==", ("var", "$0"), ("var", "$1")), ("cmp", "==", ("var", "$0"), ("var", "$1"))]) is None
    assert _coalesce_membership("or", [("cmp", "==", ("var", "$0"), ("lit", "int", 1)), ("cmp", "==", ("var", "$1"), ("lit", "int", 2))]) is None

    # 3. emit_code_expr nested None propagation
    bad = ("opaque", "raw")
    assert emit_code_expr(("subscript", bad, ("lit", "int", 0)), "python", {}) is None
    assert emit_code_expr(("call", "f", bad), "python", {}) is None
    assert emit_code_expr(("null_test", "identity", bad), "python", {}) is None
    assert emit_code_expr(("not", ("null_test", "identity", bad)), "python", {}) is None
    assert emit_code_expr(("not", bad), "python", {}) is None
    assert emit_code_expr(("and", ("attr", ("var", "$0"), "a"), bad), "python", {"$0": "o"}) is None
    assert emit_code_expr(("cmp", "==", bad, ("lit", "int", 1)), "python", {}) is None

    # 4. Parameterless global rule, invalid span, overlapping spans, nested accept return, comment header
    g_tree = ("and", ("sym", "FLAG_A"), ("sym", "FLAG_B"))
    fg1 = Fragment("python", Location("g.py", 1, 1), (0, 10), "a", "accept", g_tree, (), "")
    fg2 = Fragment("python", Location("g.py", 2, 2), (20, 30), "b", "accept", g_tree, (), "")
    assert "no local object parameters" in recommend_finding(Finding("id_g", "RD001", "MEDIUM", (fg1, fg2)), verify=False).advisory_note

    d = tmp_path / "edges"
    d.mkdir()
    src = "# top comment\ndef a(o):\n    if o.flag:\n        return o.ready and not o.hold\n    return False\n"
    (d / "e.py").write_text(src, encoding="utf-8", newline="\n")
    tree_ab = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))
    bad_span_f = Fragment("python", Location("e.py", 4, 4), (0, 9999), "a", "accept", tree_ab, (("$0", "o"),), "")
    assert "Invalid byte span" in recommend_finding(Finding("id_bs", "RD001", "MEDIUM", (bad_span_f, bad_span_f)), root=d, verify=False).advisory_note

    idx_ret = src.index("o.ready")
    nested_acc = Fragment("python", Location("e.py", 4, 4), (idx_ret, idx_ret + len("o.ready and not o.hold")), "a", "accept", tree_ab, (("$0", "o"),), "")
    assert "nested inside an outer" in recommend_finding(Finding("id_na", "RD001", "MEDIUM", (nested_acc, nested_acc)), root=d, verify=False).advisory_note

    # Comment header + overlapping spans on unnested return
    src2 = "# comment\ndef a(o):\n    return o.ready and not o.hold\n"
    (d / "e2.py").write_text(src2, encoding="utf-8", newline="\n")
    idx2 = src2.index("o.ready")
    ov_f = Fragment("python", Location("e2.py", 3, 3), (idx2, idx2 + len("o.ready and not o.hold")), "a", "accept", tree_ab, (("$0", "o"),), "")
    assert "overlapping spans" in recommend_finding(Finding("id_ov", "RD001", "MEDIUM", (ov_f, ov_f)), root=d, verify=False).advisory_note
