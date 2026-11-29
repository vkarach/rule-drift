import pytest

from ruledrift import config, pipeline

PLAIN = "export function a(order) {\n  return order.paid && !order.hold && order.total > 0;\n}\n"
COPIES = {
    "typed.ts": "export function b(o: Order): boolean {\n  return o.paid && !o.hold && o.total > 0;\n}\n",
    "casts.ts": "export const b = (o?: any) =>\n  (o as Order).paid && !o!.hold && (o.total satisfies number) > 0;\n",
    "assert.ts": "export const b = <T,>(o: T) => (<Order>o).paid && !(<Order>o).hold && (<Order>o).total > 0;\n",
    "view.tsx": "export function b(o: Order) {\n  return o.paid && !o.hold && o.total > 0;\n}\n"
                "export const View = () => <div>ok</div>;\n",
    "modern.mts": "export const b = (o: Order) => o.paid && !o.hold && o.total > 0;\n",
    "legacy.cts": "const b = (o: Order): o is Paid => o.paid && !o.hold && o.total > 0;\n",
    "destructured.ts": "export function b(o: Order = fallback) {\n  if (!(o.paid && !o.hold && o.total > 0)) return false;\n"
                       "  return true;\n}\n",
}


def check(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return pipeline.run(tmp_path, config.Config())


@pytest.mark.parametrize("name", [name for name in COPIES if name != "assert.ts"])
def test_a_typescript_copy_matches_the_javascript_rule(tmp_path, name):
    report = check(tmp_path, {"plain.js": PLAIN, name: COPIES[name]})

    assert [(f.rule, len(f.locations)) for f in report.findings] == [("RD001", 2)]
    assert not report.incomplete


def test_angle_bracket_assertions_are_transparent(tmp_path):
    report = check(tmp_path, {"plain.js": PLAIN, "assert.ts": COPIES["assert.ts"].replace("<T,>", "")})

    assert [(f.rule, len(f.locations)) for f in report.findings] == [("RD001", 2)]


def test_a_missing_term_in_a_typescript_copy_is_drift(tmp_path):
    text = "export function b(o: Order): boolean {\n  return o.paid && !o.hold;\n}\n"
    report = check(tmp_path, {"plain.js": PLAIN, "typed.ts": text})

    assert [f.rule for f in report.findings] == ["RD002"]


def test_declarations_without_values_are_valid_typescript(tmp_path):
    report = check(tmp_path, {"types.d.ts": "declare const limit: number;\ninterface Order { paid: boolean }\n"})

    assert not report.incomplete
    assert not report.findings
