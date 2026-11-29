"""Canonical normalization of language-neutral condition trees (Stage 1 A1, Stage 2 A4).

Operates on the tuple S-expression contract in `model.Fragment.tree`, e.g.:
    ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))

Mathematical & algebraic canonicalization passes (all 100% deterministic):
1. Uniform lowering of adapter tuple conventions (vars, attrs, calls, cmp, literals).
2. Reject-to-accept duality (`form == "reject"` -> `Not(tree)`).
3. Boolean literal folding (`x == true -> x`, `x != false -> x`).
4. Comparison orientation (`0 < x -> x > 0`).
5. Negation Normal Form (De Morgan, double negation, negated comparisons `!(x <= 0) -> x > 0`).
6. Associative flattening, idempotence, complement law (`a && !a -> false`),
   absorption law (`a && (a || b) -> a`), and distributive factoring
   (`(a && b) || (a && c) -> a && (b || c)`).
7. Numeric bound subsumption inside `and` (`x > 0 && x >= 10 -> x >= 10`).
8. Existence-check noise stripping (`x && x.attr`, `x != null && x.attr`).
9. Order-independent canonical alpha-renaming (`$0, $1, ...`) and operand sorting.
"""

from __future__ import annotations

from ast import literal_eval
from itertools import permutations
from typing import Any, Mapping

from .model import Fragment

COMPARE_OPS = frozenset({"==", "!=", "<", "<=", ">", ">="})

_NEGATE_CMP: dict[str, str] = {
    "==": "!=",
    "!=": "==",
    "<": ">=",
    "<=": ">",
    ">": "<=",
    ">=": "<",
}

_FLIP_CMP: dict[str, str] = {
    "==": "==",
    "!=": "!=",
    "<": ">",
    "<=": ">=",
    ">": "<",
    ">=": "<=",
}


def _make_lit(val: Any) -> tuple:
    """Create a type-tagged literal tuple so bool True never collides with int 1."""
    if val is None:
        return ("lit", "null", None)
    if isinstance(val, bool):
        return ("lit", "bool", val)
    if isinstance(val, int):
        return ("lit", "int", val)
    if isinstance(val, float):
        if val.is_integer():
            return ("lit", "int", int(val))
        return ("lit", "float", val)
    return ("lit", "str", str(val))


def is_node(node: Any) -> bool:
    """A non-empty tuple tree node."""
    return isinstance(node, tuple) and bool(node)


def _is_lit(node: Any) -> bool:
    return isinstance(node, tuple) and len(node) == 3 and node[0] == "lit"


def _is_numeric_lit(node: Any) -> bool:
    return _is_lit(node) and node[1] in ("int", "float")


def _is_var(node: Any) -> bool:
    return isinstance(node, tuple) and len(node) == 2 and node[0] == "var"


_OP_ALIASES: dict[str, str] = {
    "===": "==",
    "!==": "!=",
    "is": "==",
    "is not": "!=",
    "&&": "and",
    "||": "or",
    "!": "not",
}

_LENGTH_CALLS = frozenset({"len", "count", "size", "length"})
_NON_EMPTY_BOUNDS = frozenset({(">", 0), ("!=", 0), (">=", 1)})
_EMPTY_BOUNDS = frozenset({("==", 0), ("<=", 0), ("<", 1)})
# Two ordered operands: ("add", a, b), ("sub", a, b), ("in", member, container)
_BINARY_TAGS = frozenset({"add", "sub", "in"})


def _parse_dev_b_literal(node_type: str, raw_val: Any) -> tuple:
    """Parse Dev B adapter `("literal", node_type, value)` tuples into canonical `("lit", ...)`."""
    nt = str(node_type).lower()
    if nt in ("none", "null"):
        return ("lit", "null", None)
    if nt == "true":
        return ("lit", "bool", True)
    if nt == "false":
        return ("lit", "bool", False)
    if nt == "bool":
        if isinstance(raw_val, bool):
            return ("lit", "bool", raw_val)
        return ("lit", "bool", str(raw_val).lower() == "true")
    if nt in ("integer", "int"):
        try:
            return _make_lit(int(str(raw_val), 0))
        except ValueError:
            return ("opaque", str(raw_val))
    if nt in ("float", "number"):
        try:
            return _make_lit(float(raw_val))
        except ValueError:
            return ("opaque", str(raw_val))
    if nt in ("string", "str"):
        return ("lit", "str", str(raw_val))
    return _make_lit(raw_val)


def _lower_infix_compare(parts: tuple[Any, ...]) -> tuple:
    """Lower Dev B infix/chained `("compare", a, op1, b, op2, c, ...)` into canonical `cmp`/`and`."""
    # First collapse 2-token Python operators: ("is", "not") -> "is not", ("not", "in") -> "not in"
    tokens: list[Any] = []
    i = 0
    while i < len(parts):
        if (
            i + 1 < len(parts)
            and parts[i] == "is"
            and parts[i + 1] == "not"
        ):
            tokens.append("is not")
            i += 2
        elif (
            i + 1 < len(parts)
            and parts[i] == "not"
            and parts[i + 1] == "in"
        ):
            tokens.append("not in")
            i += 2
        else:
            tokens.append(parts[i])
            i += 1

    # Expect odd length >= 3: expr0, op0, expr1, op1, expr2, ...
    if len(tokens) < 3 or len(tokens) % 2 == 0:
        return ("opaque", repr(("compare", *parts)))

    cmps: list[tuple] = []
    for idx in range(0, len(tokens) - 2, 2):
        lhs = _canonicalize_raw(tokens[idx])
        raw_op = str(tokens[idx + 1])
        rhs = _canonicalize_raw(tokens[idx + 2])
        if raw_op in ("in", "not in"):
            tag = "in" if raw_op == "in" else "not_in"
            cmps.append(_canonicalize_raw((tag, tokens[idx], tokens[idx + 2])))
        else:
            op = _OP_ALIASES.get(raw_op, raw_op)
            cmps.append(("cmp", op, lhs, rhs))

    return cmps[0] if len(cmps) == 1 else ("and", *cmps)


def _constant_elements(text: str) -> list[tuple] | None:
    try:
        value = literal_eval(text)
    except (SyntaxError, ValueError):
        return None
    if isinstance(value, (tuple, list, set, frozenset)) and all(
        v is None or isinstance(v, (bool, int, float, str)) for v in value
    ):
        return [_make_lit(v) for v in value]
    return None


def _is_element_list(node: Any) -> bool:
    if isinstance(node, list):
        return True
    return isinstance(node, tuple) and (not node or not isinstance(node[0], str))


def _lower_membership(target: tuple, operands: tuple) -> tuple:
    # One tagged operand is the container itself; several operands or a bare sequence list elements
    elements: Any = operands
    if len(operands) == 1:
        if _is_element_list(operands[0]):
            elements = operands[0]
        else:
            container = _canonicalize_raw(operands[0])
            elements = _constant_elements(container[1]) if container[0] == "opaque" else None
            if elements is None:
                return ("in", target, container)
    if not elements:
        return _make_lit(False)
    equalities = tuple(("cmp", "==", target, _canonicalize_raw(v)) for v in elements)
    return equalities[0] if len(equalities) == 1 else ("or", *equalities)


def _canonicalize_raw(node: Any) -> tuple:
    """Lower adapter tuple variations into a uniform internal tuple AST."""
    if isinstance(node, str):
        return ("var", node)
    if node is None or isinstance(node, (bool, int, float)):
        return _make_lit(node)
    if not isinstance(node, tuple) or len(node) == 0:
        return ("opaque", repr(node))

    tag = _OP_ALIASES.get(str(node[0]), node[0])
    if tag in ("var", "id") and len(node) == 2:
        return ("var", str(node[1]))

    # Dev B convention: ("name", "$0") is a local placeholder; ("name", "can_dispatch") or
    # ("global", "MIN_AGE") is a global symbol! JS `undefined` maps to a dedicated undefined literal.
    if tag in ("name", "global") and len(node) == 2:
        s = str(node[1])
        if tag == "global" and s == "undefined":
            return ("lit", "undefined", None)
        return ("var", s) if s.startswith("$") else ("sym", s)

    if tag == "sym" and len(node) == 2:
        return ("sym", str(node[1]))

    if tag == "group" and len(node) == 2:
        return _canonicalize_raw(node[1])

    if tag == "expr" and len(node) == 2:
        raw = str(node[1])
        if raw == "undefined":
            return ("lit", "undefined", None)
        return ("opaque", raw)

    if tag == "keyword" and len(node) == 3:
        return ("keyword", str(node[1]), _canonicalize_raw(node[2]))

    if tag in ("attr", "optional_attr") and len(node) == 3:
        return ("attr", _canonicalize_raw(node[1]), str(node[2]))

    if tag == "predicate" and len(node) == 4:
        raw_pred_op = str(node[1])
        if raw_pred_op in ("in", "not in"):
            mem_tag = "in" if raw_pred_op == "in" else "not_in"
            return _canonicalize_raw((mem_tag, node[2], node[3]))
        pred_op = _OP_ALIASES.get(raw_pred_op, raw_pred_op)
        if pred_op in COMPARE_OPS:
            return ("cmp", pred_op, _canonicalize_raw(node[2]), _canonicalize_raw(node[3]))
        return ("predicate", pred_op, _canonicalize_raw(node[2]), _canonicalize_raw(node[3]))

    if tag in ("null_test", "destructured") and len(node) == 3:
        return (tag, node[1], _canonicalize_raw(node[2]))

    if tag == "literal" and len(node) == 3:
        return _parse_dev_b_literal(node[1], node[2])

    if tag in ("lit", "const", "num", "str", "bool"):
        if len(node) == 3 and tag == "lit" and node[1] in ("null", "undefined", "bool", "int", "float", "str"):
            return node
        if len(node) == 2:
            return _make_lit(node[1])
        return _make_lit(None)

    if tag in ("null", "none"):
        return ("lit", "null", None)

    if tag == "not" and len(node) == 2:
        return ("not", _canonicalize_raw(node[1]))

    if tag == "unary" and len(node) == 3 and _OP_ALIASES.get(str(node[1]), node[1]) == "not":
        return ("not", _canonicalize_raw(node[2]))

    if tag in ("and", "or"):
        return (tag, *(_canonicalize_raw(child) for child in node[1:]))

    if tag in ("binop", "binary") and len(node) >= 4:
        op_norm = _OP_ALIASES.get(str(node[1]), str(node[1]))
        if op_norm in ("and", "or"):
            return (op_norm, *(_canonicalize_raw(c) for c in node[2:]))
        if op_norm in COMPARE_OPS and len(node) == 4:
            return ("cmp", op_norm, _canonicalize_raw(node[2]), _canonicalize_raw(node[3]))

    if tag in ("ite", "if", "ternary") and len(node) == 4:
        cond = _canonicalize_raw(node[1])
        then_e = _canonicalize_raw(node[2])
        else_e = _canonicalize_raw(node[3])
        return ("or", ("and", cond, then_e), ("and", ("not", cond), else_e))

    if tag in ("in", "not_in") and len(node) >= 3:
        membership = _lower_membership(_canonicalize_raw(node[1]), node[2:])
        return ("not", membership) if tag == "not_in" else membership

    if tag in ("+", "add", "-", "sub") and len(node) == 3:
        op_name = "add" if tag in ("+", "add") else "sub"
        return (op_name, _canonicalize_raw(node[1]), _canonicalize_raw(node[2]))

    if tag in ("cmp", "compare") and len(node) >= 4:
        # Distinguish prefix ("cmp", ">=", l, r) from Dev B infix/chained ("compare", l, ">=", r, ...)
        first = node[1]
        if (
            len(node) == 4
            and isinstance(first, str)
            and (_OP_ALIASES.get(first, first) in COMPARE_OPS)
        ):
            cmp_op = _OP_ALIASES.get(first, first)
            return ("cmp", cmp_op, _canonicalize_raw(node[2]), _canonicalize_raw(node[3]))
        return _lower_infix_compare(node[1:])

    if tag in COMPARE_OPS and len(node) == 3:
        return ("cmp", str(tag), _canonicalize_raw(node[1]), _canonicalize_raw(node[2]))

    if tag in ("subscript", "optional_subscript") and len(node) == 3:
        return (tag, _canonicalize_raw(node[1]), _canonicalize_raw(node[2]))

    if tag in ("call", "optional_call") and len(node) >= 2:
        fn = node[1]
        if isinstance(fn, str) and not fn.startswith("$"):
            norm_fn: Any = fn
        elif isinstance(fn, tuple) and len(fn) == 2 and fn[0] in ("name", "sym") and not str(fn[1]).startswith("$"):
            norm_fn = str(fn[1])
        else:
            norm_fn = _canonicalize_raw(fn)
        norm_args = tuple(_canonicalize_raw(a) for a in node[2:])
        # JS literal array membership: `['SK', 'CZ', 'DE'].includes(x)` -> `x in ('SK', 'CZ', 'DE')`
        if (
            len(norm_args) == 1
            and isinstance(norm_fn, tuple)
            and len(norm_fn) == 3
            and norm_fn[0] == "attr"
            and norm_fn[2] == "includes"
            and isinstance(norm_fn[1], tuple)
            and len(norm_fn[1]) == 2
            and norm_fn[1][0] == "opaque"
        ):
            raw_seq = str(norm_fn[1][1]).strip()
            if raw_seq.startswith(("[", "(")) and raw_seq.endswith(("]", ")")):
                try:
                    parsed_seq = literal_eval(raw_seq)
                except (SyntaxError, ValueError):
                    parsed_seq = None
                if (
                    isinstance(parsed_seq, (list, tuple))
                    and 1 <= len(parsed_seq) <= 16
                    and all(isinstance(v, (str, int, float, bool)) or v is None for v in parsed_seq)
                ):
                    return _lower_membership(norm_args[0], tuple(_make_lit(v) for v in parsed_seq))
        return (tag, norm_fn, *norm_args)

    return (
        tag,
        *(
            _canonicalize_raw(c) if (isinstance(c, str) and c.startswith("$"))
            else (c if isinstance(c, str) else _canonicalize_raw(c))
            for c in node[1:]
        ),
    )


def _fold_bool_literals(node: tuple) -> tuple:
    tag = node[0]
    if tag in ("var", "lit", "opaque"):
        return node
    if tag == "attr":
        return ("attr", _fold_bool_literals(node[1]), node[2])
    if tag == "in":
        return ("in", _fold_bool_literals(node[1]), _fold_bool_literals(node[2]))
    if tag == "call":
        fn = node[1] if isinstance(node[1], str) else _fold_bool_literals(node[1])
        return ("call", fn, *(_fold_bool_literals(a) for a in node[2:]))
    if tag == "not":
        inner = _fold_bool_literals(node[1])
        if _is_lit(inner) and inner[1] == "bool":
            return _make_lit(not inner[2])
        return ("not", inner)
    if tag in ("and", "or"):
        return (tag, *(_fold_bool_literals(c) for c in node[1:]))
    if tag == "cmp":
        op, left, right = node[1], _fold_bool_literals(node[2]), _fold_bool_literals(node[3])
        if op in ("==", "!="):
            if _is_lit(right) and right[1] == "bool":
                positive = (op == "==") == bool(right[2])
                return left if positive else ("not", left)
            if _is_lit(left) and left[1] == "bool":
                positive = (op == "==") == bool(left[2])
                return right if positive else ("not", right)
        return ("cmp", op, left, right)
    return node


def _mirror_cmp(node: tuple) -> tuple:
    op, left, right = node[1], node[2], node[3]
    if op not in _FLIP_CMP:
        return node
    if left[0] == "sub" and _is_numeric_lit(right):
        return ("cmp", _FLIP_CMP[op], ("sub", left[2], left[1]), _make_lit(-right[2]))
    return ("cmp", _FLIP_CMP[op], right, left)


def _order_key(node: tuple) -> tuple[str, str]:
    return _var_blind_key(node), render_tree(node)


def _var_blind_key(node: Any) -> str:
    if isinstance(node, str):
        return node
    if not is_node(node):
        return repr(node)
    tag = node[0]
    if tag == "var":
        return "*"
    if tag == "attr":
        return f"{_var_blind_key(node[1])}.{node[2]}"
    if tag == "lit":
        return f"lit:{node[1]}:{node[2]!r}"
    if tag == "not":
        return f"!({_var_blind_key(node[1])})"
    if tag in ("and", "or"):
        parts = sorted(_var_blind_key(c) for c in node[1:])
        return f"{tag}({','.join(parts)})"
    if tag == "cmp":
        return min(
            f"cmp({op},{_var_blind_key(left)},{_var_blind_key(right)})"
            for _, op, left, right in (node, _mirror_cmp(node))
        )
    if tag == "call":
        fn = node[1] if isinstance(node[1], str) else _var_blind_key(node[1])
        args = ",".join(_var_blind_key(a) for a in node[2:])
        return f"call({fn},{args})"
    return f"{tag}({','.join(_var_blind_key(c) for c in node[1:])})"


def _extract_linear_terms(node: tuple) -> tuple[dict[tuple, int], int | float] | None:
    """Decompose an add/sub expression into ({atom: coeff}, constant) if linear."""
    tag = node[0]
    if _is_numeric_lit(node):
        return ({}, node[2])
    if tag == "add" and len(node) == 3:
        l_dec = _extract_linear_terms(node[1])
        r_dec = _extract_linear_terms(node[2])
        if l_dec is None or r_dec is None:
            return None
        terms = dict(l_dec[0])
        for k, v in r_dec[0].items():
            nv = terms.get(k, 0) + v
            if nv == 0:
                terms.pop(k, None)
            else:
                terms[k] = nv
        return (terms, l_dec[1] + r_dec[1])
    if tag == "sub" and len(node) == 3:
        l_dec = _extract_linear_terms(node[1])
        r_dec = _extract_linear_terms(node[2])
        if l_dec is None or r_dec is None:
            return None
        terms = dict(l_dec[0])
        for k, v in r_dec[0].items():
            nv = terms.get(k, 0) - v
            if nv == 0:
                terms.pop(k, None)
            else:
                terms[k] = nv
        return (terms, l_dec[1] - r_dec[1])
    return ({node: 1}, 0)


def _canonicalize_linear_cmp(op: str, left: tuple, right: tuple) -> tuple | None:
    """Reduce linear arithmetic comparisons:
    - `x - 10 >= 0` -> `x >= 10`
    - `x + 5 >= 15` -> `x >= 10`
    - `a - b >= 0`  -> `a >= b`
    - `a >= b + 10` -> `sub(a, b) >= 10` (matches `a - b >= 10`)
    """
    if left[0] not in ("add", "sub") and right[0] not in ("add", "sub"):
        return None
    l_dec = _extract_linear_terms(left)
    r_dec = _extract_linear_terms(right)
    if l_dec is None or r_dec is None:
        return None
    # Move all variable terms to LHS and constant to RHS: sum(coeff * atom) <op> rhs_const
    terms = dict(l_dec[0])
    for k, v in r_dec[0].items():
        nv = terms.get(k, 0) - v
        if nv == 0:
            terms.pop(k, None)
        else:
            terms[k] = nv
    rhs_const = r_dec[1] - l_dec[1]

    # Pure constant comparison (e.g. x - x >= 0 -> 0 >= 0 -> True)
    if not terms:
        if op == "==":
            return _make_lit(0 == rhs_const)
        if op == "!=":
            return _make_lit(0 != rhs_const)
        if op == "<":
            return _make_lit(0 < rhs_const)
        if op == "<=":
            return _make_lit(0 <= rhs_const)
        if op == ">":
            return _make_lit(0 > rhs_const)
        if op == ">=":
            return _make_lit(0 >= rhs_const)
        return None

    # Single atom with unit coefficient: `±x <op> c`
    if len(terms) == 1:
        atom, coeff = next(iter(terms.items()))
        if coeff == 1:
            return ("cmp", op, atom, _make_lit(rhs_const))
        if coeff == -1:
            return ("cmp", _FLIP_CMP[op], atom, _make_lit(-rhs_const))

    # Two atoms with opposite unit coefficients: `a - b <op> c`
    if len(terms) == 2:
        items = list(terms.items())
        if sorted(c for _, c in items) != [-1, 1]:
            return None
        pos, neg = (a for c in (1, -1) for a, coeff in items if coeff == c)
        if rhs_const == 0:
            # `a - b >= 0` -> `a >= b` (oriented canonically)
            if _order_key(pos) > _order_key(neg):
                return ("cmp", _FLIP_CMP[op], neg, pos)
            return ("cmp", op, pos, neg)
        # Canonicalize sign of `pos - neg` by structural key
        if _order_key(pos) > _order_key(neg):
            return ("cmp", _FLIP_CMP[op], ("sub", neg, pos), _make_lit(-rhs_const))
        return ("cmp", op, ("sub", pos, neg), _make_lit(rhs_const))

    return None


def _orient_comparisons(node: tuple) -> tuple:
    tag = node[0]
    if tag in ("var", "lit", "opaque"):
        return node
    if tag == "attr":
        return ("attr", _orient_comparisons(node[1]), node[2])
    if tag == "call":
        fn = node[1] if isinstance(node[1], str) else _orient_comparisons(node[1])
        return ("call", fn, *(_orient_comparisons(a) for a in node[2:]))
    if tag == "keyword":
        return ("keyword", node[1], _orient_comparisons(node[2]))
    if tag in _BINARY_TAGS:
        return (tag, _orient_comparisons(node[1]), _orient_comparisons(node[2]))
    if tag == "not":
        return ("not", _orient_comparisons(node[1]))
    if tag in ("and", "or"):
        return (tag, *(_orient_comparisons(c) for c in node[1:]))
    if tag == "cmp":
        op, left, right = node[1], _orient_comparisons(node[2]), _orient_comparisons(node[3])
        lin = _canonicalize_linear_cmp(op, left, right)
        if lin is not None:
            return lin
        oriented = ("cmp", op, left, right)
        if _is_lit(left) and not _is_lit(right):
            return _mirror_cmp(oriented)
        if not _is_lit(left) and not _is_lit(right) and _order_key(left) > _order_key(right):
            return _mirror_cmp(oriented)
        return oriented
    return node


def _length_bound(node: tuple) -> tuple:
    # a length is never negative, so these spellings mean exactly the same
    op, left, right = node[1], node[2], node[3]
    measured = (left[:2] == ("call", "len") and len(left) == 3) or (left[0] == "attr" and left[2] == "length")
    if measured and _is_numeric_lit(right):
        if (op, right[2]) in _NON_EMPTY_BOUNDS:
            return ("cmp", "!=", left, _make_lit(0))
        if (op, right[2]) in _EMPTY_BOUNDS:
            return ("cmp", "==", left, _make_lit(0))
    return node


def _to_nnf(node: tuple, negated: bool = False) -> tuple:
    """Negation Normal Form: De Morgan, double negation, and comparison negation."""
    tag = node[0]
    if tag == "not":
        return _to_nnf(node[1], not negated)
    if tag in ("and", "or"):
        new_op = ("or" if tag == "and" else "and") if negated else tag
        return (new_op, *(_to_nnf(c, negated) for c in node[1:]))
    if tag == "cmp":
        if negated and node[1] in _NEGATE_CMP:
            return _length_bound(("cmp", _NEGATE_CMP[node[1]], node[2], node[3]))
        return _length_bound(node)
    if _is_lit(node) and node[1] == "bool":
        return _make_lit(not node[2]) if negated else node
    return ("not", node) if negated else node


def _negate_atomic(node: tuple) -> tuple:
    """Quick syntactic negation of an already-NNF node for complement checking."""
    if node[0] == "not":
        return node[1]
    if node[0] == "cmp" and node[1] in _NEGATE_CMP:
        return _length_bound(("cmp", _NEGATE_CMP[node[1]], node[2], node[3]))
    return ("not", node)


def _cmp_implies(stronger: tuple, weaker: tuple) -> bool:
    """Return True if numeric comparison `stronger` mathematically implies `weaker`."""
    if stronger[0] != "cmp" or weaker[0] != "cmp":
        return False
    if stronger[2] != weaker[2]:
        return False
    if not (_is_numeric_lit(stronger[3]) and _is_numeric_lit(weaker[3])):
        return False
    op1, v1 = stronger[1], stronger[3][2]
    op2, v2 = weaker[1], weaker[3][2]
    # Lower bounds: x > v1 or x >= v1
    if op1 == ">=" and op2 == ">=":
        return v1 >= v2
    if op1 == ">=" and op2 == ">":
        return v1 > v2
    if op1 == ">" and op2 in (">", ">="):
        return v1 >= v2
    # Upper bounds: x < v1 or x <= v1
    if op1 == "<=" and op2 == "<=":
        return v1 <= v2
    if op1 == "<=" and op2 == "<":
        return v1 < v2
    if op1 == "<" and op2 in ("<", "<="):
        return v1 <= v2
    # Equality implies any satisfied bound
    if op1 == "==":
        if op2 == ">":
            return v1 > v2
        if op2 == ">=":
            return v1 >= v2
        if op2 == "<":
            return v1 < v2
        if op2 == "<=":
            return v1 <= v2
        if op2 == "!=":
            return v1 != v2
    return False


def _subsume_numeric_bounds(conjuncts: list[tuple]) -> list[tuple]:
    """Drop redundant looser numeric bounds inside `and` (e.g. `x > 0 && x >= 10` -> `x >= 10`)."""
    kept: list[tuple] = []
    for idx, term in enumerate(conjuncts):
        if term[0] == "cmp" and _is_numeric_lit(term[3]):
            if any(
                j != idx and other != term and _cmp_implies(other, term)
                for j, other in enumerate(conjuncts)
            ):
                continue
        kept.append(term)
    return kept


def _simplify_boolean(node: tuple) -> tuple:
    """Flatten, deduplicate, apply complement/absorption laws, factor common conjuncts,
    and subsume redundant numeric bounds."""
    tag = node[0]
    if tag == "not":
        inner = _simplify_boolean(node[1])
        if inner[0] == "not":
            return inner[1]
        return ("not", inner)
    if tag not in ("and", "or"):
        return node

    flat: list[tuple] = []
    for raw_child in node[1:]:
        child = _simplify_boolean(raw_child)
        if child[0] == tag:
            flat.extend(child[1:])
        else:
            flat.append(child)

    identity = True if tag == "and" else False
    absorber = not identity

    deduped: list[tuple] = []
    seen: set[tuple] = set()
    for item in flat:
        if _is_lit(item) and item[1] == "bool":
            if bool(item[2]) == absorber:
                return _make_lit(absorber)
            continue
        if item not in seen:
            seen.add(item)
            deduped.append(item)

    if not deduped:
        return _make_lit(identity)
    if len(deduped) == 1:
        return deduped[0]

    # Complement law: `a && !a -> false`, `a || !a -> true`
    term_set = set(deduped)
    for item in deduped:
        if _negate_atomic(item) in term_set:
            return _make_lit(absorber)

    # Absorption law: `a && (a || b) -> a`, `a || (a && b) -> a`
    dual = "or" if tag == "and" else "and"
    absorbed: list[tuple] = []
    for item in deduped:
        if item[0] == dual and any(sub in term_set for sub in item[1:]):
            continue
        absorbed.append(item)
    deduped = absorbed
    if len(deduped) == 1:
        return deduped[0]

    # Numeric bound subsumption inside `and`
    if tag == "and":
        deduped = _subsume_numeric_bounds(deduped)
        if len(deduped) == 1:
            return deduped[0]

    # Distributive factoring inside `or`: `(a && b) || (a && c) -> a && (b || c)`
    if tag == "or" and len(deduped) >= 2:
        branch_sets: list[set[tuple]] = [
            set(item[1:]) if item[0] == "and" else {item} for item in deduped
        ]
        common = set.intersection(*branch_sets)
        if common:
            common_list = sorted(common, key=render_tree)
            rem_branches: list[tuple] = []
            for bset in branch_sets:
                rem = sorted(bset - common, key=render_tree)
                if not rem:
                    # `a || (a && b) -> a`
                    return _simplify_boolean(("and", *common_list))
                rem_branches.append(rem[0] if len(rem) == 1 else ("and", *rem))
            factored_or = _simplify_boolean(("or", *rem_branches))
            return _simplify_boolean(("and", *common_list, factored_or))

    return (tag, *deduped)


def _existence_target(term: tuple) -> tuple | None:
    """If `term` is an existence guard (`x` or `x != null`), return target `x`."""
    if term[0] in ("var", "attr"):
        return term
    if term[0] == "not":
        negated = term[1]
        if negated[0] == "null_test" and negated[1] in ("identity", "nullish"):
            return negated[2] if negated[2][0] in ("var", "attr") else None
    if term[0] == "cmp" and term[1] == "!=":
        if _is_lit(term[3]) and term[3][1] in ("null", "undefined") and term[2][0] in ("var", "attr"):
            return term[2]
    return None


def _accesses_member_of(node: tuple, target: tuple) -> bool:
    """Whether evaluating this node requires a member of the target."""
    tag = node[0]
    if tag == "attr":
        if node[1] == target:
            return True
        return _accesses_member_of(node[1], target)
    if tag == "call":
        fn = node[1]
        if isinstance(fn, str) and fn in _LENGTH_CALLS and any(a == target for a in node[2:]):
            return True
        if isinstance(fn, tuple) and _accesses_member_of(fn, target):
            return True
        return any(_accesses_member_of(a, target) for a in node[2:])
    if tag == "not":
        return _accesses_member_of(node[1], target)
    if tag in ("and", "or"):
        # Short-circuit evaluation can skip a member access in just one operand.
        return all(_accesses_member_of(c, target) for c in node[1:])
    if tag in ("keyword", "null_test"):
        return _accesses_member_of(node[2], target)
    if tag in _BINARY_TAGS:
        return _accesses_member_of(node[1], target) or _accesses_member_of(node[2], target)
    if tag == "cmp":
        return _accesses_member_of(node[2], target) or _accesses_member_of(node[3], target)
    return False


def has_domain_anchor(node: tuple) -> bool:
    """Return True if `node` references at least one domain symbol (attribute, call,
    or non-null/non-bool literal).

    Filters generic boilerplate like `if a is None and b is None:` or `if not a and not b:`
    that otherwise floods real codebases with false positives after variable alpha-renaming.
    """
    if not node:
        return False
    tag = node[0]
    if tag in ("attr", "call", "sym", "opaque", "destructured"):
        return True
    if tag in ("keyword", "null_test"):
        return has_domain_anchor(node[2])
    if tag == "lit":
        return node[1] in ("int", "float", "str")
    if tag == "not":
        return has_domain_anchor(node[1])
    if tag in ("and", "or"):
        return any(has_domain_anchor(c) for c in node[1:])
    if tag in _BINARY_TAGS or tag in ("subscript", "optional_subscript"):
        return has_domain_anchor(node[1]) or has_domain_anchor(node[2])
    if tag == "optional_call":
        return True
    if tag == "cmp":
        return has_domain_anchor(node[2]) or has_domain_anchor(node[3])
    return False


def _drop_existence_checks(node: tuple) -> tuple:
    """Drop a receiver check already implied by a member test."""
    tag = node[0]
    if tag == "not":
        return ("not", _drop_existence_checks(node[1]))
    if tag not in ("and", "or"):
        return node
    children = [_drop_existence_checks(c) for c in node[1:]]
    if tag == "or":
        return (tag, *children)
    kept = []
    for idx, term in enumerate(children):
        target = _existence_target(term)
        if target is not None and any(
            _accesses_member_of(other, target) for j, other in enumerate(children) if j != idx
        ):
            continue
        kept.append(term)
    if len(kept) > 1:
        return (tag, *kept)
    return (kept or children)[0]


_NOT_OP_CHARS = frozenset(" +-*/%&|^<>=?:,")


def _is_wrapped_in_parens(text: str) -> bool:
    if len(text) < 2 or text[0] != "(" or text[-1] != ")":
        return False
    depth = 0
    for idx, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and idx < len(text) - 1:
                return False
    return depth == 0


def needs_not_parens(node: tuple, rendered: str) -> bool:
    """Return True if negating `node` with `!` requires parentheses for precedence."""
    if not is_node(node):
        return False
    tag = node[0]
    if tag in ("and", "or", "in", "cmp", "predicate"):
        return True
    if tag in ("add", "sub"):
        return False  # render_tree already wraps add/sub in parentheses
    if tag == "opaque":
        stripped = rendered.strip()
        if _is_wrapped_in_parens(stripped):
            return False
        return any(ch in _NOT_OP_CHARS for ch in stripped)
    return False


def shared_attribute_marks(*trees: tuple) -> dict[str, str]:
    """Return `.attr` keys that make `render_tree` keep the object in front of `attr`."""
    marks: dict[str, str] = {}
    for tree in trees:
        owners: dict[str, set[str]] = {}
        stack = [tree]
        while stack:
            node = stack.pop()
            if node[0] == "attr" and _is_var(node[1]):
                owners.setdefault(node[2], set()).add(node[1][1])
            stack.extend(child for child in node[1:] if isinstance(child, tuple))
        marks.update({f".{attr}": "" for attr, objects in owners.items() if len(objects) > 1})
    return marks


def render_tree(
    node: tuple,
    *,
    human: bool = False,
    names: Mapping[str, str] | None = None,
    num_formats: Mapping[int, str] | None = None,
) -> str:
    """Render a normalized tuple tree into a deterministic string."""
    if isinstance(node, str):
        return str(names.get(node, node) if names else node)
    tag = node[0]
    if tag == "var":
        return str(names.get(node[1], node[1]) if names else node[1])
    if tag == "sym":
        return str(node[1])
    if tag == "keyword":
        return f"{node[1]}={render_tree(node[2], human=human, names=names, num_formats=num_formats)}"
    if tag == "null_test":
        operand = render_tree(node[2], human=human, names=names, num_formats=num_formats)
        operator = {"identity": "is", "nullish": "==", "strict": "==="}[node[1]]
        return f"({operand} {operator} {'None' if node[1] == 'identity' else 'null'})"
    if tag == "opaque":
        return str(node[1]) if human else f"opaque({node[1]})"
    if tag == "destructured":
        if human:
            prop = str(node[1]).split("=", 1)[0].rsplit(".", 1)[-1]
            return prop or render_tree(node[2], human=True, names=names, num_formats=num_formats)
        return f"destructured({node[1]}, {render_tree(node[2], human=human, names=names, num_formats=num_formats)})"
    if tag == "predicate" and len(node) == 4 and human:
        lhs = render_tree(node[2], human=True, names=names, num_formats=num_formats)
        rhs = render_tree(node[3], human=True, names=names, num_formats=num_formats)
        return f"{lhs} {node[1]} {rhs}"
    if tag in ("subscript", "optional_subscript") and len(node) == 3 and human:
        obj = render_tree(node[1], human=True, names=names, num_formats=num_formats)
        idx = render_tree(node[2], human=True, names=names, num_formats=num_formats)
        return f"{obj}[{idx}]"
    if tag == "attr":
        base = render_tree(node[1], human=human, names=names, num_formats=num_formats)
        attr_name = str(node[2])
        if (
            human
            and _is_var(node[1])
            and str(node[1][1]).startswith("$")
            and f".{attr_name}" not in (names or ())
            and not (
                names
                and any(
                    k != node[1][1] and not k.startswith(".") and v == attr_name
                    for k, v in names.items()
                )
            )
        ):
            return attr_name
        return f"{base}.{attr_name}"
    if tag == "lit":
        vtype, val = node[1], node[2]
        if vtype == "null":
            return "null"
        if vtype == "undefined":
            return "undefined"
        if vtype == "bool":
            return "true" if val else "false"
        if vtype == "str":
            return repr(val)
        if human and num_formats and vtype == "int" and val in num_formats:
            return num_formats[val]
        return str(val)
    if tag == "not":
        inner = render_tree(node[1], human=human, names=names, num_formats=num_formats)
        if needs_not_parens(node[1], inner):
            return f"!({inner})"
        return f"!{inner}"
    if tag in ("and", "or"):
        sep = " && " if tag == "and" else " || "
        parts: list[str] = []
        for child in node[1:]:
            s = render_tree(child, human=human, names=names, num_formats=num_formats)
            if child[0] in ("and", "or") and child[0] != tag:
                s = f"({s})"
            parts.append(s)
        return sep.join(parts)
    if tag == "cmp":
        lhs = render_tree(node[2], human=human, names=names, num_formats=num_formats)
        rhs = render_tree(node[3], human=human, names=names, num_formats=num_formats)
        return f"{lhs} {node[1]} {rhs}"
    if tag == "in":
        lhs = render_tree(node[1], human=human, names=names, num_formats=num_formats)
        rhs = render_tree(node[2], human=human, names=names, num_formats=num_formats)
        return f"{lhs} in {rhs}"
    if tag in ("add", "sub"):
        sym = "+" if tag == "add" else "-"
        lhs = render_tree(node[1], human=human, names=names, num_formats=num_formats)
        rhs = render_tree(node[2], human=human, names=names, num_formats=num_formats)
        return f"({lhs} {sym} {rhs})"
    if tag in ("call", "optional_call"):
        fn = node[1] if isinstance(node[1], str) else render_tree(node[1], human=human, names=names, num_formats=num_formats)
        args = ", ".join(render_tree(a, human=human, names=names, num_formats=num_formats) for a in node[2:])
        return f"{fn}({args})" if (human or tag == "call") else f"optional_call({fn}, {args})"
    return f"{tag}({', '.join(str(c) if not isinstance(c, tuple) else render_tree(c, human=human, names=names, num_formats=num_formats) for c in node[1:])})"


def _collect_vars(node: tuple, out: set[str]) -> None:
    if node[0] == "var":
        out.add(str(node[1]))
        return
    for child in node[1:]:
        if isinstance(child, tuple):
            _collect_vars(child, out)


def _var_contexts(node: tuple, target: str, path: str, acc: list[str]) -> None:
    tag = node[0]
    if tag == "var":
        if node[1] == target:
            acc.append(path or "root")
    elif tag == "attr":
        _var_contexts(node[1], target, f"{path}.attr({node[2]})", acc)
    elif tag == "call":
        fn_key = node[1] if isinstance(node[1], str) else _var_blind_key(node[1])
        if isinstance(node[1], tuple):
            _var_contexts(node[1], target, f"{path}.callee", acc)
        for idx, a in enumerate(node[2:]):
            _var_contexts(a, target, f"{path}.arg({fn_key},{idx})", acc)
    elif tag == "not":
        _var_contexts(node[1], target, f"{path}.not", acc)
    elif tag in ("and", "or"):
        for c in node[1:]:
            _var_contexts(c, target, f"{path}.{tag}", acc)
    elif tag == "keyword":
        _var_contexts(node[2], target, f"{path}.kw({node[1]})", acc)
    elif tag in ("null_test", "destructured"):
        _var_contexts(node[2], target, f"{path}.{tag}({node[1]})", acc)
    elif tag in _BINARY_TAGS:
        _var_contexts(node[1], target, f"{path}.{tag}L", acc)
        _var_contexts(node[2], target, f"{path}.{tag}R", acc)
    elif tag == "cmp":
        # Reading both spellings keeps the signature independent of which one was written
        for _, op, left, right in (node, _mirror_cmp(node)):
            _var_contexts(left, target, f"{path}.cmpL({op},{_var_blind_key(right)})", acc)
            _var_contexts(right, target, f"{path}.cmpR({op},{_var_blind_key(left)})", acc)
    elif tag not in ("lit", "opaque", "sym"):
        label = ",".join(c for c in node[1:] if isinstance(c, str))
        for idx, child in enumerate(node[1:]):
            if isinstance(child, tuple):
                _var_contexts(child, target, f"{path}.{tag}({label},{idx})", acc)


def _reads_backwards(node: tuple) -> bool:
    left, right = node[2], node[3]
    if left[0] == "sub" and _is_numeric_lit(right):
        return render_tree(left[1]) > render_tree(left[2])
    return not _is_lit(left) and not _is_lit(right) and render_tree(left) > render_tree(right)


def _rename_and_sort(node: tuple, mapping: dict[str, str]) -> tuple:
    tag = node[0]
    if tag == "var":
        return ("var", mapping.get(node[1], node[1]))
    children = [_rename_and_sort(c, mapping) if isinstance(c, tuple) else c for c in node[1:]]
    if tag in ("and", "or"):
        children.sort(key=render_tree)
    renamed = (tag, *children)
    return _mirror_cmp(renamed) if tag == "cmp" and _reads_backwards(renamed) else renamed


_RECEIVER_NAMES = frozenset({"self", "this"})


def _canonical_mapping(
    node: tuple,
    receiver_vars: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """Order-independent canonical alpha-renaming ($0, $1, ...).

    When 2+ distinct local variables appear and one is a method receiver (`self`/`this`),
    pin it to `$self` so opposite binary comparators (`self.x && !other.x` vs
    `other.x && !self.x`) are never falsely merged (A7). Single-variable rules still
    normalize to `$0` so `self.ready && !self.hold` matches `order.ready && !order.hold`.
    """
    found: set[str] = set()
    _collect_vars(node, found)
    if not found:
        return {}

    if len(found) == 1:
        only = next(iter(found))
        return {only: "$0"}

    pinned: dict[str, str] = {}
    free_vars: list[str] = []
    for var_name in sorted(found):
        if var_name in receiver_vars:
            pinned[var_name] = "$self"
        else:
            free_vars.append(var_name)

    if not free_vars:
        return pinned

    if len(free_vars) == 1:
        return {**pinned, free_vars[0]: "$0"}

    sig_groups: dict[tuple[str, ...], list[str]] = {}
    for var_name in free_vars:
        ctx: list[str] = []
        _var_contexts(node, var_name, "", ctx)
        sig = tuple(sorted(ctx))
        sig_groups.setdefault(sig, []).append(var_name)

    ordered_groups = [sig_groups[sig] for sig in sorted(sig_groups)]

    if all(len(g) == 1 for g in ordered_groups):
        return {**pinned, **{g[0]: f"${idx}" for idx, g in enumerate(ordered_groups)}}

    if len(free_vars) <= 4:
        best_map: dict[str, str] = {}
        best_str: str | None = None

        def _search(group_idx: int, slot: int, current_map: dict[str, str]) -> None:
            nonlocal best_map, best_str
            if group_idx == len(ordered_groups):
                cand_str = render_tree(_rename_and_sort(node, current_map))
                if best_str is None or cand_str < best_str:
                    best_str = cand_str
                    best_map = current_map
                return
            grp = ordered_groups[group_idx]
            for perm in permutations(grp):
                next_map = dict(current_map)
                for offset, var_name in enumerate(perm):
                    next_map[var_name] = f"${slot + offset}"
                _search(group_idx + 1, slot + len(grp), next_map)

        _search(0, 0, dict(pinned))
        return best_map

    mapping = dict(pinned)
    slot = 0
    for grp in ordered_groups:
        for var_name in sorted(grp):
            mapping[var_name] = f"${slot}"
            slot += 1
    return mapping


def count_terms(node: tuple) -> int:
    """Count atomic condition terms in a normalized tree (applied last, Plan L141)."""
    if not node:
        return 0
    tag = node[0]
    if tag in ("and", "or"):
        return sum(count_terms(c) for c in node[1:])
    if tag == "not" and isinstance(node[1], tuple) and node[1][0] in ("and", "or"):
        return count_terms(node[1])
    return 1


def normalize_tree(
    tree: tuple,
    *,
    form: str = "accept",
    bindings: tuple[tuple[str, str], ...] = (),
) -> tuple:
    """Normalize a raw condition tuple tree into canonical algebraic NNF form."""
    return _normalize_naming(tree, form, bindings)[0]


def _normalize_naming(
    tree: tuple, form: str, bindings: tuple[tuple[str, str], ...]
) -> tuple[tuple, dict[str, str]]:
    if not tree:
        return (), {}
    node = _canonicalize_raw(tree)
    node = _fold_bool_literals(node)
    node = _orient_comparisons(node)
    if form == "reject":
        # Simplify receiver guards while they are still conjunctions in the source condition.
        # A null disjunct in a source rule can select a distinct outcome and must survive.
        node = _drop_existence_checks(_simplify_boolean(_to_nnf(node, negated=False)))
    node = _to_nnf(node, negated=form == "reject")
    node = _simplify_boolean(node)
    node = _drop_existence_checks(node)
    node = _simplify_boolean(node)
    receiver_vars = frozenset(
        placeholder for placeholder, local_name in bindings if local_name in _RECEIVER_NAMES
    ) | _RECEIVER_NAMES
    mapping = _canonical_mapping(node, receiver_vars=receiver_vars)
    local_names = dict(bindings)
    names = {canonical: local_names.get(original, original) for original, canonical in mapping.items()}
    return _rename_and_sort(node, mapping), names


def normalize(fragment: Fragment) -> tuple:
    """Canonical form: placeholders for local names, sorted operands. Stage 1 (A1)."""
    return normalize_with_names(fragment)[0]


def normalize_with_names(fragment: Fragment) -> tuple[tuple, dict[str, str]]:
    return _normalize_naming(fragment.tree, fragment.form, fragment.bindings)
