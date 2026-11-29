import json
import re
from pathlib import Path

from fixtures.fragments import READY_NOT_HOLD

from ruledrift import adapters
from ruledrift.cli import main
from ruledrift.detect import detect
from ruledrift.model import Fragment, Location
from ruledrift.parsing import parse

PATCH_B_JS = Path(__file__).parent / "fixtures" / "patch_b_js" / "dispatch.js"
PATCH_B_PY = Path(__file__).parent.parent / "examples" / "patch_b" / "dispatch.py"
EXPRESSION = b"o.ready && !o.hold"


def extract(source: bytes) -> list[Fragment]:
    return adapters.extract("javascript", "dispatch.js", parse("javascript", source), source)


def test_javascript_patch_b_has_three_fragments_in_source_order():
    source = PATCH_B_JS.read_bytes()
    spans = [match.span() for match in re.finditer(re.escape(EXPRESSION), source)]
    expected = [
        Fragment(
            language="javascript",
            loc=Location("dispatch.js", line, line),
            span=span,
            symbol=symbol,
            form="accept",
            tree=READY_NOT_HOLD,
            bindings=(("$0", "o"),),
            text=EXPRESSION.decode(),
        )
        for line, symbol, span in zip((4, 5, 6), ("portal", "api", "batch"), spans, strict=True)
    ]

    assert extract(source) == expected


def test_same_rule_in_javascript_and_python_is_reported_per_language():
    python = PATCH_B_PY.read_bytes()
    py_fragments = adapters.extract("python", "dispatch.py", parse("python", python), python)
    js_fragments = extract(PATCH_B_JS.read_bytes())

    assert [fragment.tree for fragment in py_fragments] == [fragment.tree for fragment in js_fragments]
    findings = detect(py_fragments + js_fragments)

    assert [(finding.rule, finding.risk, finding.edits_required) for finding in findings] == [("RD001", "MEDIUM", 3)] * 2
    assert sorted([fragment.language for fragment in finding.locations] for finding in findings) == [
        ["javascript"] * 3,
        ["python"] * 3,
    ]


def test_cli_reports_javascript_patch_b(tmp_path, capsys):
    assert main(["check", str(PATCH_B_JS), "--out", str(tmp_path), "--no-cache"]) == 1

    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    [finding] = report["findings"]
    assert (report["risk"], finding["rule"]) == ("MEDIUM", "RD001")
    assert [fragment["symbol"] for fragment in finding["locations"]] == ["portal", "api", "batch"]
    out = capsys.readouterr().out
    assert all(loc in out for loc in ("dispatch.js:4", "dispatch.js:5", "dispatch.js:6"))  # every copy, one per line


def test_function_definition_is_extracted_once_even_with_three_references():
    source = b"""function canDispatch(order) {
    return order.ready && !order.hold;
}
const checks = {portal: canDispatch, api: canDispatch, batch: canDispatch};
const number = x => x + 1;
"""

    [fragment] = extract(source)

    assert (fragment.symbol, fragment.tree) == ("canDispatch", READY_NOT_HOLD)
    assert fragment.bindings == (("$0", "order"),)


def test_multiline_arrow_keeps_utf8_offsets_and_binding_names():
    prefix = "// café\nconst rules = {'pórtal': ({ready}, order = {}) => ".encode()
    expression = b"(ready /* checked */\n    && !order.hold)"
    source = prefix + expression + b"};\n"

    [fragment] = extract(source)

    assert fragment.symbol == "pórtal"
    assert fragment.bindings == (("$0", "ready"), ("$1", "order"))
    assert fragment.loc == Location("dispatch.js", 2, 3)
    assert fragment.span == (len(prefix), len(prefix) + len(expression))
    assert fragment.tree == (
        "and", ("destructured", "parameter[0].ready", "$0"), ("not", ("attr", "$1", "hold")),
    )


def test_local_aliases_are_renamed_but_call_names_are_preserved():
    source = b"""const approval = order => {
    const paid = order.paid;
    return paid && isApproved(order);
};
"""

    [fragment] = extract(source)

    assert fragment.symbol == "approval"
    assert fragment.tree == ("and", ("attr", "$0", "paid"), ("call", "isApproved", "$0"))  # const alias folded
    assert fragment.bindings == (("$0", "order"),)


def test_numeric_operator_and_literal_drift_reaches_detector():
    source = b"""const rules = {
    web: o => o.paid && o.amount > 0,
    mobile: o => o.paid && o.amount >= 1,
};"""

    [finding] = detect(extract(source))

    assert (finding.rule, finding.risk, finding.edits_required) == ("RD002", "HIGH", 2)
    assert "amount > 0" in finding.difference[0] and "amount >= 1" in finding.difference[0]


def test_javascript_comparison_and_optional_access_keep_semantic_differences():
    source = b"""const rules = {
    strict: o => o.status === "pending" && o.ready,
    loose: o => o.status == 'pending' && o.ready,
    optional: o => o.status === 'pending' && o?.ready,
    bracket: o => o.status === 'pending' && o["ready"],
};"""

    strict, loose, optional, bracket = extract(source)

    assert strict.tree == bracket.tree
    assert strict.tree != loose.tree
    assert strict.tree != optional.tree


def test_parentheses_can_end_optional_chaining():
    source = b"""const safe = o => o?.customer.active;
const grouped = o => (o?.customer).active;
"""

    safe, grouped = extract(source)

    assert safe.tree != grouped.tree


def test_syntax_error_in_one_arrow_does_not_hide_the_next(tmp_path):
    source = tmp_path / "dispatch.mjs"
    source.write_bytes(b"const broken = o => (o.ready && );\nconst valid = o => o.ready && !o.hold;\n")
    out = tmp_path / "out"

    assert main(["check", str(source), "--out", str(out), "--no-cache"]) == 0

    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["skipped"] == ["dispatch.mjs"]
    [fragment] = extract(source.read_bytes())
    assert (fragment.symbol, fragment.tree) == ("valid", READY_NOT_HOLD)
