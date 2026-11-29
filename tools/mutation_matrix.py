# usage: uv run python tools/mutation_matrix.py [--all]   (exit 0 = every case as expected)
import argparse
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from ruledrift import config, pipeline

# a term is (field, operator, value), and "truthy" or "falsy" has no value
RULES = {
    "four": [("status", "==", "paid"), ("total", ">=", 100), ("hold", "falsy", None), ("region", "==", "US")],
    "three": [("active", "truthy", None), ("age", ">=", 18), ("banned", "falsy", None)],
    "two": [("verified", "truthy", None), ("balance", ">", 0)],
}
MUTATIONS = ["same", "drop", "add", "or", "number", "boundary", "string", "negation"]
NEGATED = {"==": "!=", "!=": "==", ">=": "<", "<": ">=", ">": "<=", "<=": ">"}
FLIPPED = {"truthy": "falsy", "falsy": "truthy"}
MOVED = {">=": ">", ">": ">="}


def mutate(terms, kind):
    changed = list(terms)
    if kind == "same":
        return changed, "and"
    if kind == "drop":
        return (changed[:-1], "and") if len(changed) > 2 else None
    if kind == "add":
        return changed + [("consent", "truthy", None)], "and"
    if kind == "or":
        return changed, "or"
    for i, (field, op, value) in enumerate(changed):
        if kind == "number" and isinstance(value, int):
            changed[i] = (field, op, value + 25)
        elif kind == "boundary" and op in MOVED:
            changed[i] = (field, MOVED[op], value)
        elif kind == "string" and isinstance(value, str):
            changed[i] = (field, op, value + "_x")
        elif kind == "negation" and op in FLIPPED:
            changed[i] = (field, FLIPPED[op], value)
        else:
            continue
        return changed, "and"
    return None


def js_term(term, ref, negate=False):
    field, op, value = term
    name = ref(field)
    if op in FLIPPED:
        return name if (op == "truthy") != negate else f"!{name}"
    op = NEGATED[op] if negate else op
    op = {"==": "===", "!=": "!=="}.get(op, op)
    return f"{name} {op} {value}" if isinstance(value, int) else f'{name} {op} "{value}"'


def py_term(term, ref, negate=False):
    field, op, value = term
    name = ref(field)
    if op in FLIPPED:
        return name if (op == "truthy") != negate else f"not {name}"
    op = NEGATED[op] if negate else op
    return f"{name} {op} {value}" if isinstance(value, int) else f'{name} {op} "{value}"'


def with_constants(terms, render, ref):
    return [re.sub(r" \d+$", f" MIN_{t[0].upper()}", render(t, ref)) if isinstance(t[2], int) else render(t, ref)
            for t in terms]


def js_forms(terms, glue):
    joiner = " && " if glue == "and" else " || "

    def dot(field):
        return f"o.{field}"

    def join(ref, chosen=terms):
        return joiner.join(js_term(t, ref) for t in chosen)

    def function(body, params="o"):
        return f"export function check({params}) {{\n{body}\n}}\n"

    whole = join(dot)
    fields = ", ".join(t[0] for t in terms)
    aliases = "".join(f"  const v_{t[0]} = o.{t[0]};\n" for t in terms)
    constants = "".join(f"const MIN_{t[0].upper()} = {t[2]};\n" for t in terms if isinstance(t[2], int))
    forms = {
        "return": function(f"  return {whole};"),
        "arrow": f"export const check = (o) => {whole};\n",
        "renamed": f"export function check(item) {{\n  return {join(lambda f: 'item.' + f)};\n}}\n",
        "reordered": function(f"  return {join(dot, terms[::-1])};"),
        "if_true": function(f"  if ({whole}) {{\n    return true;\n  }}\n  return false;"),
        "if_else": function(f"  if ({whole}) {{\n    return true;\n  }} else {{\n    return false;\n  }}"),
        "ternary": function(f"  return {whole} ? true : false;"),
        "boolean_call": function(f"  return Boolean({whole});"),
        "double_bang": function(f"  return !!({whole});"),
        "local_var": function(f"  const ok = {whole};\n  return ok;"),
        "optional_chain": function(f"  return {join(lambda f: 'o?.' + f)};"),
        "alias": function(f"{aliases}  return {join(lambda f: 'v_' + f)};"),
        "destructure_param": function(f"  return {join(str)};", "{ " + fields + " }"),
        "destructure_body": function(f"  const {{ {fields} }} = o;\n  return {join(str)};"),
        "bracket": function(f"  return {join(lambda f: 'o[' + chr(34) + f + chr(34) + ']')};"),
        "string_result": function(f'  if ({whole}) {{\n    return "approved";\n  }}\n  return "rejected";'),
        "object_result": function(f"  if (!({whole})) {{\n    return {{ ok: false }};\n  }}\n  return {{ ok: true }};"),
        "work_if": function(f"  if ({whole}) {{\n    ship(o);\n  }}"),
        "filter": f"export function pick(list) {{\n  return list.filter((o) => {whole});\n}}\n",
        "method": f"export class Order {{\n  check() {{\n    return {join(lambda f: 'this.' + f)};\n  }}\n}}\n",
        "negated_whole": function(f"  if (!({whole})) return false;\n  return true;"),
        "named_const": constants + function(f"  return {joiner.join(with_constants(terms, js_term, dot))};"),
    }
    if glue == "and":
        rejects = [(t[0], js_term(t, dot, True)) for t in terms]
        half = len(terms) // 2
        forms["guards"] = function("".join(f"  if ({test}) return false;\n" for _, test in rejects) + "  return true;")
        forms["guards_throw"] = function(
            "".join(f'  if ({test}) throw new Error("no");\n' for _, test in rejects) + "  save(o);")
        forms["guards_string"] = function(
            "".join(f'  if ({test}) return "{field}";\n' for field, test in rejects) + '  return "ok";')
        forms["nested_if"] = function(
            "".join(f"  if ({js_term(t, dot)}) {{\n" for t in terms) + "  return true;\n"
            + "  }\n" * len(terms) + "  return false;")
        forms["split_vars"] = function(
            f"  const first = {join(dot, terms[:half])};\n  const rest = {join(dot, terms[half:])};\n"
            "  return first && rest;")
    return forms


def py_forms(terms, glue):
    joiner = f" {glue} "

    def dot(field):
        return f"o.{field}"

    def join(ref, chosen=terms):
        return joiner.join(py_term(t, ref) for t in chosen)

    def function(body, params="o"):
        return f"def check({params}):\n{body}\n"

    whole = join(dot)
    aliases = "".join(f"    v_{t[0]} = o.{t[0]}\n" for t in terms)
    constants = "".join(f"MIN_{t[0].upper()} = {t[2]}\n" for t in terms if isinstance(t[2], int))
    listed = ", ".join(py_term(t, dot) for t in terms)
    forms = {
        "return": function(f"    return {whole}"),
        "lambda": f"check = lambda o: {whole}\n",
        "renamed": function(f"    return {join(lambda f: 'item.' + f)}", "item"),
        "reordered": function(f"    return {join(dot, terms[::-1])}"),
        "if_true": function(f"    if {whole}:\n        return True\n    return False"),
        "if_else": function(f"    if {whole}:\n        return True\n    else:\n        return False"),
        "ternary": function(f"    return True if {whole} else False"),
        "boolean_call": function(f"    return bool({whole})"),
        "local_var": function(f"    ok = {whole}\n    return ok"),
        "alias": function(f"{aliases}    return {join(lambda f: 'v_' + f)}"),
        "subscript": function(f"    return {join(lambda f: 'o[' + chr(34) + f + chr(34) + ']')}"),
        "string_result": function(f'    if {whole}:\n        return "approved"\n    return "rejected"'),
        "work_if": function(f"    if {whole}:\n        ship(o)"),
        "comprehension": f"def pick(items):\n    return [o for o in items if {whole}]\n",
        "method": f"class Order:\n    def check(self):\n        return {join(lambda f: 'self.' + f)}\n",
        "negated_whole": function(f"    if not ({whole}):\n        return False\n    return True"),
        "named_const": constants + function(f"    return {joiner.join(with_constants(terms, py_term, dot))}"),
        "all_any": function(f"    return {'all' if glue == 'and' else 'any'}([{listed}])"),
    }
    if glue == "and":
        rejects = [(t[0], py_term(t, dot, True)) for t in terms]
        half = len(terms) // 2
        forms["guards"] = function(
            "".join(f"    if {test}:\n        return False\n" for _, test in rejects) + "    return True")
        forms["guards_raise"] = function(
            "".join(f'    if {test}:\n        raise ValueError("no")\n' for _, test in rejects) + "    save(o)")
        forms["guards_string"] = function(
            "".join(f'    if {test}:\n        return "{field}"\n' for field, test in rejects) + '    return "ok"')
        forms["nested_if"] = function(
            "".join("    " * (i + 1) + f"if {py_term(t, dot)}:\n" for i, t in enumerate(terms))
            + "    " * (len(terms) + 1) + "return True\n    return False")
        forms["split_vars"] = function(
            f"    first = {join(dot, terms[:half])}\n    rest = {join(dot, terms[half:])}\n    return first and rest")
    return forms


def cases():
    for ext, render in (("js", js_forms), ("py", py_forms)):
        for name, terms in RULES.items():
            original = render(terms, "and")["return"]
            for kind in MUTATIONS:
                mutated = mutate(terms, kind)
                if mutated is None:
                    continue
                expected = ["RD001"] if kind == "same" else ["RD002"]
                for form, code in render(*mutated).items():
                    yield ext, form, f"{name}/{kind}", original, code, expected


def found_rules(folder, ext, original, copy):
    folder.mkdir()
    (folder / f"a.{ext}").write_text(original, encoding="utf-8")
    (folder / f"b.{ext}").write_text(copy, encoding="utf-8")
    return sorted({finding.rule for finding in pipeline.run(folder, config.load(folder)).findings})


def main():
    parser = argparse.ArgumentParser(prog="mutation_matrix")
    parser.add_argument("--all", action="store_true", help="list every miss, not only the first six of a form")
    args = parser.parse_args()
    passed, misses = defaultdict(int), defaultdict(list)
    with tempfile.TemporaryDirectory() as temporary:
        for number, (ext, form, label, original, copy, expected) in enumerate(cases()):
            got = found_rules(Path(temporary) / str(number), ext, original, copy)
            passed[ext, form] += got == expected
            if got != expected:
                misses[ext, form].append(f"{label}:{','.join(got) or '-'}")
    for key in sorted(passed, key=lambda k: (k[0], passed[k] / (passed[k] + len(misses[k])))):
        shown = misses[key] if args.all else misses[key][:6]
        print(f"{key[0]} {key[1]:18} {passed[key]:3}/{passed[key] + len(misses[key]):<3} {' '.join(shown)}")
    ok = sum(passed.values())
    total = ok + sum(map(len, misses.values()))
    print(f"total {ok}/{total} = {100 * ok / total:.1f}%")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
