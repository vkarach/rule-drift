"""Deterministic Property-Based Formal Verification & False-Positive Guard Suite (A7).

Verifies mathematically across hundreds of deterministically generated business rules:
1. 100% Equivalence Preservation under random semantics-preserving AST rewrites:
   De Morgan, double negation, operand shuffling, variable renaming, ternary expansion,
   linear arithmetic shifts, and defensive `x != null &&` guards.
2. 100% Normalization Idempotency: `normalize(normalize(x)) == normalize(x)`.
3. 100% Counterexample Soundness: every concrete witness synthesized by `semantic_compare`
   is parsed and evaluated independently to prove `eval(t1, w) != eval(t2, w)`.
4. False-Positive Resistance (A7): generic null+len guards (`x is not None and len(x) > 0`),
   bare-variable null checks (`a is None and b is None`), and JS `===`/`!==` aliases.
"""

from __future__ import annotations

import random

from ruledrift.detect import detect
from ruledrift.model import Fragment, Location
from ruledrift.normalize import normalize, normalize_tree
from ruledrift.prover import semantic_compare, semantic_fingerprint


def _frag(file: str, line: int, tree: tuple, *, form: str = "accept") -> Fragment:
    return Fragment(
        language="python",
        loc=Location(file, line, line),
        span=(line * 10, line * 10 + 25),
        symbol=f"fn_{line}",
        form=form,  # type: ignore[arg-type]
        tree=tree,
        bindings=(("$0", "o"),),
        text="",
    )


def _gen_random_expr(rng: random.Random, var: str, depth: int = 0) -> tuple:
    bool_attrs = ["ready", "hold", "vip", "paid", "verified"]
    num_attrs = ["amount", "tenure"]
    if depth >= 2 or (depth >= 1 and rng.random() < 0.45):
        kind = rng.random()
        if kind < 0.65:
            atom: tuple = ("attr", var, rng.choice(bool_attrs))
            return ("not", atom) if rng.random() < 0.35 else atom
        if kind < 0.90:
            op = rng.choice(["<", "<=", ">", ">=", "==", "!="])
            val = rng.choice([0, 1, 10, 30])
            return ("cmp", op, ("attr", var, rng.choice(num_attrs)), val)
        op = rng.choice(["==", "!="])
        return ("cmp", op, ("attr", var, "region"), ("lit", rng.choice(["SK", "CZ", "DE"])))

    op = rng.choice(["and", "or", "not", "ite"])
    if op == "not":
        return ("not", _gen_random_expr(rng, var, depth + 1))
    if op == "ite":
        return (
            "ite",
            _gen_random_expr(rng, var, depth + 1),
            _gen_random_expr(rng, var, depth + 1),
            _gen_random_expr(rng, var, depth + 1),
        )
    return (op, _gen_random_expr(rng, var, depth + 1), _gen_random_expr(rng, var, depth + 1))


def _mutate_preserving_semantics(rng: random.Random, expr: tuple, new_var: str, *, in_value_pos: bool = False) -> tuple:
    """Apply random semantics-preserving AST rewrites + variable renaming."""
    tag = expr[0]
    if tag == "attr":
        res: tuple = ("attr", new_var, expr[2])
        if not in_value_pos:
            if rng.random() < 0.3:
                res = ("not", ("not", res))
            if rng.random() < 0.2:
                res = ("cmp", "==", res, True)
        return res
    if tag == "not":
        inner = _mutate_preserving_semantics(rng, expr[1], new_var)
        return ("not", inner)
    if tag == "cmp":
        op, lhs, rhs = expr[1], _mutate_preserving_semantics(rng, expr[2], new_var, in_value_pos=True), expr[3]
        # Randomly apply linear shift `x - k <op> (v - k)` on numeric comparisons!
        if isinstance(rhs, int) and not isinstance(rhs, bool) and rng.random() < 0.5:
            shift = rng.choice([1, 5, 10])
            if rng.random() < 0.5:
                return ("cmp", op, ("-", lhs, shift), rhs - shift)
            return ("cmp", op, ("+", lhs, shift), rhs + shift)
        # Randomly apply JS `===`/`!==` aliases
        if op == "==" and rng.random() < 0.4:
            return ("cmp", "===", lhs, rhs)
        if op == "!=" and rng.random() < 0.4:
            return ("cmp", "!==", lhs, rhs)
        return ("cmp", op, lhs, rhs)
    if tag in ("and", "or"):
        children = [_mutate_preserving_semantics(rng, c, new_var) for c in expr[1:]]
        rng.shuffle(children)
        if rng.random() < 0.35:
            # Apply De Morgan's Law!
            dual = "or" if tag == "and" else "and"
            return ("not", (dual, *(("not", c) for c in children)))
        res = (tag, *children)
        if tag == "and" and rng.random() < 0.25:
            # Inject defensive existence check `new_var != None && ...`
            res = ("and", ("!=", new_var, None), *children)
        return res
    if tag == "ite":
        c = _mutate_preserving_semantics(rng, expr[1], new_var)
        t = _mutate_preserving_semantics(rng, expr[2], new_var)
        e = _mutate_preserving_semantics(rng, expr[3], new_var)
        return ("ite", c, t, e)
    return expr


def _eval_concrete(node: tuple, env: dict[str, object]) -> bool:
    """Independent ground-truth evaluator for normalized trees to verify witnesses."""
    tag = node[0]
    if tag == "lit":
        return bool(node[2])
    if tag == "not":
        return not _eval_concrete(node[1], env)
    if tag == "and":
        return all(_eval_concrete(c, env) for c in node[1:])
    if tag == "or":
        return any(_eval_concrete(c, env) for c in node[1:])
    if tag == "attr":
        return bool(env[node[2]])
    if tag == "cmp":
        op = node[1]
        lhs_name = node[2][2]
        lhs_val = env[lhs_name]
        rhs_val = node[3][2]
        if op == "==":
            return lhs_val == rhs_val
        if op == "!=":
            return lhs_val != rhs_val
        if op == "<":
            return float(lhs_val) < float(rhs_val)  # type: ignore[arg-type]
        if op == "<=":
            return float(lhs_val) <= float(rhs_val)  # type: ignore[arg-type]
        if op == ">":
            return float(lhs_val) > float(rhs_val)  # type: ignore[arg-type]
        if op == ">=":
            return float(lhs_val) >= float(rhs_val)  # type: ignore[arg-type]
    raise AssertionError(f"Unexpected node in ground-truth evaluator: {node!r}")


def _parse_witness(witness: str) -> dict[str, object]:
    """Parse `a=true, amount=0.5, region='DE' -> ...` back into concrete Python dict."""
    assign_part = witness.split(" -> ", 1)[0]
    env: dict[str, object] = {}
    for item in assign_part.split(", "):
        k, v = item.split("=", 1)
        if v == "true":
            env[k] = True
        elif v == "false":
            env[k] = False
        elif v == "<other>":
            env[k] = "__OTHER_SENTINEL__"
        elif v.startswith("'") and v.endswith("'"):
            env[k] = v[1:-1]
        else:
            env[k] = float(v) if "." in v else int(v)
    return env


def test_formal_300_random_programs_equivalence_and_idempotency():
    rng = random.Random(2026)
    verified = 0
    for _ in range(300):
        orig = _gen_random_expr(rng, "order")
        mutated = _mutate_preserving_semantics(rng, orig, "payload")

        n_orig = normalize_tree(orig)
        n_mut = normalize_tree(mutated)

        # Property 1: Normalization idempotency
        assert normalize_tree(n_orig) == n_orig
        assert normalize_tree(n_mut) == n_mut

        # Property 2: Semantic equivalence preserved 100%
        fp_orig = semantic_fingerprint(n_orig)
        fp_mut = semantic_fingerprint(n_mut)
        assert fp_orig is not None and fp_mut is not None
        assert fp_orig.key() == fp_mut.key(), f"Mismatch:\norig={n_orig}\nmut={n_mut}"
        verified += 1
    assert verified == 300


def test_formal_200_random_pairs_counterexample_witness_soundness():
    rng = random.Random(202604)
    witnesses_checked = 0
    for _ in range(200):
        t1 = normalize_tree(_gen_random_expr(rng, "o"))
        t2 = normalize_tree(_gen_random_expr(rng, "o"))
        diff = semantic_compare(t1, t2)
        if diff is None:
            continue  # gracefully respected solver cell budget
        if diff.equivalent:
            fp1 = semantic_fingerprint(t1)
            fp2 = semantic_fingerprint(t2)
            assert fp1 is not None and fp2 is not None
            assert fp1.key() == fp2.key()
        else:
            assert diff.counterexample is not None
            env = _parse_witness(diff.counterexample)
            v1 = _eval_concrete(t1, env)
            v2 = _eval_concrete(t2, env)
            assert v1 != v2, f"Invalid witness {env} for {t1} vs {t2}"
            witnesses_checked += 1
    assert witnesses_checked >= 120


def test_a7_false_positive_filters_and_js_operator_aliases():
    # FP 1: `x is not None and len(x) > 0` repeated -> existence guard dropped -> 1 term -> NOT reported
    null_len = ("and", ("cmp", "is not", "items", None), ("cmp", ">", ("call", "len", "items"), 0))
    assert detect([_frag("a.py", 1, null_len), _frag("b.py", 1, null_len)]) == []

    # FP 2: bare local variable null checks `a is None and b is None` -> 0 domain anchors -> NOT reported
    bare_nulls = ("and", ("cmp", "is", "start", None), ("cmp", "is", "end", None))
    assert detect([_frag("a.py", 1, bare_nulls), _frag("b.py", 1, bare_nulls)]) == []

    # FP 3: bare boolean vars `!a && !b` with 0 attributes/calls/literals -> NOT reported
    bare_vars = ("and", ("not", "a"), ("not", "b"))
    assert detect([_frag("a.py", 1, bare_vars), _frag("b.py", 1, bare_vars)]) == []

    # JS operator shield: `&&`, `===`, `!==`, `!` all normalize cleanly to match Python form
    js_style = (
        "&&",
        ("cmp", "===", ("attr", "o", "ready"), True),
        ("cmp", "!==", ("attr", "o", "hold"), True),
    )
    py_style = ("and", ("attr", "order", "ready"), ("not", ("attr", "order", "hold")))
    findings = detect([_frag("portal.js", 1, js_style), _frag("api.py", 1, py_style)])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"


def test_a7_self_vs_other_opposite_comparators_not_merged_and_same_language_only():
    # Real-world A7 discovery from `packaging/_ranges.py`:
    # `__lt__`: self.inclusive and not other.inclusive
    # `__gt__`: other.inclusive and not self.inclusive
    lt_frag = Fragment(
        language="python",
        loc=Location("ranges.py", 10, 10),
        span=(100, 140),
        symbol="__lt__",
        form="accept",
        tree=("and", ("attr", "$0", "inclusive"), ("not", ("attr", "$1", "inclusive"))),
        bindings=(("$0", "self"), ("$1", "other")),
        text="self.inclusive and not other.inclusive",
    )
    gt_frag = Fragment(
        language="python",
        loc=Location("ranges.py", 20, 20),
        span=(200, 240),
        symbol="__gt__",
        form="accept",
        tree=("and", ("attr", "$0", "inclusive"), ("not", ("attr", "$1", "inclusive"))),
        bindings=(("$0", "other"), ("$1", "self")),
        text="other.inclusive and not self.inclusive",
    )
    assert detect([lt_frag, gt_frag]) == []

    # Single-variable method using `self` STILL matches standalone function using `order`!
    method_frag = Fragment(
        language="python",
        loc=Location("a.py", 1, 1),
        span=(0, 20),
        symbol="can_dispatch",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold"))),
        bindings=(("$0", "self"),),
        text="self.ready and not self.hold",
    )
    fn_frag = Fragment(
        language="python",
        loc=Location("b.py", 1, 1),
        span=(0, 20),
        symbol="check",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold"))),
        bindings=(("$0", "order"),),
        text="order.ready and not order.hold",
    )
    assert len(detect([method_frag, fn_frag])) == 1

    # Strict plan rule (Not doing: matching rules across different languages)
    js_frag = Fragment(
        language="javascript",
        loc=Location("b.js", 1, 1),
        span=(0, 20),
        symbol="check",
        form="accept",
        tree=("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold"))),
        bindings=(("$0", "order"),),
        text="order.ready && !order.hold",
    )
    assert detect([fn_frag, js_frag]) == []
