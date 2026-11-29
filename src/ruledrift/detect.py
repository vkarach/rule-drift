"""Duplicate and drift detection over normalized Fragments (Stage 1 A2, Stage 2 A3/A4, Stage 3 A6).

- RD001 (risk from risk.for_rule): semantically identical rule defined in 2+ places
  (proven via canonical normalization + exact bit-vector truth-table & theory-cell prover).
- RD002 (risk from risk.for_rule): drifted copies detected via:
  1. Missing/extra conjunctive term when sharing 2+ terms (A3)
  2. Differing comparison on the same operand (A4)
  3. Exact semantic logic drift on nested/ternary/if-elif-else rules (e.g. a branch
     forgetting a guard) with concrete synthesized counterexample witnesses.

Note: RD003 (patch adds a copy of an existing rule) is assigned by `pipeline.py`
when comparing against `--base`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from itertools import permutations
from typing import Iterable, Mapping, Sequence

from . import risk as risk_mod
from .adapters._syntax import CRITICAL
from .hints import build_hint
from .model import RISK_ORDER, Finding, Fragment
from .normalize import (
    is_node,
    _collect_vars,
    _is_var,
    _rename_and_sort,
    count_terms,
    has_domain_anchor,
    normalize_with_names,
    render_tree,
    shared_attribute_marks,
)
from .prover import (
    SemanticFingerprint,
    _between,
    _eval_num_cmp,
    _fmt_num,
    _is_num_lit,
    _shift,
    semantic_compare,
    semantic_fingerprint,
)


@dataclass(frozen=True)
class _NormItem:
    fragment: Fragment
    norm_tree: tuple
    names: Mapping[str, str]
    canonical: str
    sem_key: str
    sem_fp: SemanticFingerprint | None


@dataclass(frozen=True)
class _EquivClass:
    language: str
    group_key: str
    canonical: str
    tree: tuple
    names: Mapping[str, str]
    hex_formats: Mapping[int, str]
    terms: frozenset[tuple]
    sem_fp: SemanticFingerprint | None
    operands: frozenset[tuple]
    members: tuple[_NormItem, ...]


_HEX_LIT_RE = re.compile(r"\b0[xX][0-9a-fA-F][0-9a-fA-F_]*\b")


def _extract_hex_formats(frags: Sequence[Fragment]) -> dict[int, str]:
    """Map integer values to their original hex spelling when written in hex in source."""
    formats: dict[int, str] = {}
    for frag in frags:
        for tok in _HEX_LIT_RE.findall(frag.text):
            val = int(tok.replace("_", ""), 16)
            formats.setdefault(val, tok)
    return formats


# Both aligned trees and the variable renaming applied to each
_Alignment = tuple[tuple, tuple, dict[str, str], dict[str, str]]


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.members = [1] * n

    def size(self, x: int) -> int:
        return self.members[self.find(x)]

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            root, child = sorted((ra, rb))
            self.parent[child] = root
            self.members[root] += self.members[child]


def _frag_sort_key(frag: Fragment) -> tuple[str, int, int, int, int, str]:
    return (
        frag.loc.file,
        frag.loc.start_line,
        frag.loc.end_line,
        frag.span[0],
        frag.span[1],
        frag.symbol,
    )


def _conjunctive_terms(tree: tuple) -> frozenset[tuple]:
    if tree and tree[0] == "and":
        return frozenset(tree[1:])
    return frozenset((tree,))


def _names_in(node: tuple) -> frozenset:
    if node[0] == "var":
        return frozenset()
    # a mirrored comparison changes its operator, so the operator is not part of the name
    found = {part for part in node[2 if node[0] == "cmp" else 1:] if not isinstance(part, tuple)}
    return frozenset(found).union(*(_names_in(part) for part in node[1:] if isinstance(part, tuple)))


def _operand_keys(tree: tuple) -> frozenset[tuple]:
    # every drift kind needs a shared operand, whatever the variables are called
    if tree[0] in ("and", "or", "not"):
        return frozenset().union(*(_operand_keys(child) for child in tree[1:]))
    sides = tree[2:] if tree[0] in ("cmp", "null_test") else (tree,)
    operands = [side for side in sides if side[0] != "lit"] or [tree]
    return frozenset((side[0], _names_in(side)) for side in operands)


def _show(
    node: tuple,
    names: Mapping[str, str] | None,
    num_formats: Mapping[int, str] | None = None,
) -> str:
    return render_tree(node, human=True, names=names, num_formats=num_formats)


def _numeric_counterexample(
    c1: tuple,
    c2: tuple,
    names1: Mapping[str, str] | None = None,
    names2: Mapping[str, str] | None = None,
    num_formats: Mapping[int, str] | None = None,
) -> str | None:
    """Deterministically find a clean numeric witness showing exact divergence direction."""
    if not (_is_num_lit(c1[3]) and _is_num_lit(c2[3])):
        return None
    v1 = c1[3][2]
    v2 = c2[3][2]
    lo, hi = min(v1, v2), max(v1, v2)

    below, above = _shift(lo, -1), _shift(hi, 1)
    candidates = [v1, v2]
    if lo != hi:
        candidates.append(_between(lo, hi))
    candidates.extend([below, above, _between(below, lo), _between(hi, above)])

    s1 = _show(c1, names1, num_formats)
    s2 = _show(c2, names2, num_formats)
    lhs = _show(c1[2], names1, num_formats)

    for cand in candidates:
        r1 = _eval_num_cmp(c1[1], cand, v1)
        r2 = _eval_num_cmp(c2[1], cand, v2)
        if r1 != r2:
            passes = s1 if r1 else s2
            fails = s2 if r1 else s1
            return f"{lhs} = {_fmt_num(cand, num_formats)}: satisfies '{passes}', fails '{fails}'"
    return None


def _null_comparison_target(term: tuple) -> tuple | None:
    if term[0] == "not":
        term = term[1]
    return term[2] if term[0] == "null_test" else None


def _enum_comparison_target(term: tuple) -> tuple | None:
    if term[0] == "cmp" and term[1] in ("==", "!=") and term[3][0:2] in (("lit", "str"), ("lit", "null"), ("lit", "undefined")):
        return term[2]
    return _null_comparison_target(term)


def _iter_var_alignments(t1: tuple, t2: tuple) -> list[_Alignment]:
    """Generate deterministic injective variable alignments between t1 and t2 (pinning `$self`).

    Handles multi-object drift such as:
      `rx.left > 0 and rx.days < 30 and patient.consent` (`patient=$0, rx=$1`)
      vs `rx.left > 0 and rx.days < 30` (`rx=$0`)
    by aligning `$0 -> $1` during pairwise comparison.
    """
    v1: set[str] = set()
    v2: set[str] = set()
    _collect_vars(t1, v1)
    _collect_vars(t2, v2)

    free1 = sorted(v for v in v1 if v != "$self")
    free2 = sorted(v for v in v2 if v != "$self")

    if free1 == free2 and len(free1) <= 1:
        return [(t1, t2, {}, {})]
    if len(free1) > 4 or len(free2) > 4:
        return [(t1, t2, {}, {})]

    pairs: list[_Alignment] = [(t1, t2, {}, {})]
    seen: set[tuple[tuple, tuple]] = {(t1, t2)}

    if len(free1) <= len(free2):
        for target_subset in permutations(free2, len(free1)):
            mapping = dict(zip(free1, target_subset))
            a1 = _rename_and_sort(t1, mapping)
            if (a1, t2) not in seen:
                seen.add((a1, t2))
                pairs.append((a1, t2, mapping, {}))
    else:
        for target_subset in permutations(free1, len(free2)):
            mapping = dict(zip(free2, target_subset))
            a2 = _rename_and_sort(t2, mapping)
            if (t1, a2) not in seen:
                seen.add((t1, a2))
                pairs.append((t1, a2, {}, mapping))

    return pairs


def _disjoint_strings(fp1, fp2) -> bool:
    """True if some operand is compared to strings in both copies, but never to the same string.

    `node.type == "switch_case"` and `node.type == "break_statement"` test different cases, not one
    rule that drifted.
    """
    def strings(fp) -> dict[tuple, set]:
        return {lhs: {lit for lit in lits if lit[1] == "str"} for lhs, lits in fp.enum_literals}

    s1, s2 = strings(fp1), strings(fp2)
    return any(s1[lhs] and s2[lhs] and not s1[lhs] & s2[lhs] for lhs in s1.keys() & s2.keys())


def _collect_eq_numbers(node: tuple, out: dict[tuple, set]) -> None:
    if not is_node(node):
        return
    tag = node[0]
    if tag == "cmp" and len(node) == 4 and node[1] in ("==", "!=") and _is_num_lit(node[3]):
        out.setdefault(node[2], set()).add(node[3][2])
        return
    for child in node[1:]:
        if isinstance(child, tuple):
            _collect_eq_numbers(child, out)


def _disjoint_eq_numbers(a1: tuple, a2: tuple) -> bool:
    """True if some operand compares `==`/`!=` to different non-adjacent numeric constants.

    Filters different stop-characters/magic codes (e.g. `{0x0d, 0x3a}` vs `{0x0d, 0x22}`) while
    preserving subset drift (`{200, 201, 204}` vs `{200, 201}`) and adjacent off-by-one drift
    (`limit` vs `limit + 1`).
    """
    n1: dict[tuple, set] = {}
    n2: dict[tuple, set] = {}
    _collect_eq_numbers(a1, n1)
    _collect_eq_numbers(a2, n2)
    for lhs in n1.keys() & n2.keys():
        only1 = n1[lhs] - n2[lhs]
        only2 = n2[lhs] - n1[lhs]
        if only1 and only2:
            if min(abs(v1 - v2) for v1 in only1 for v2 in only2) > 1:
                return True
    return False


def _disjoint_num_ranges(fp1: SemanticFingerprint, fp2: SemanticFingerprint) -> bool:
    """True if some operand defines two completely separate numeric ranges (2+ thresholds each,
    zero shared thresholds, and every pair separated by > 1, e.g. 0x20..0x7e vs 0x30..0x39).
    """
    t1 = {lhs: set(vs) for lhs, vs in fp1.num_thresholds}
    t2 = {lhs: set(vs) for lhs, vs in fp2.num_thresholds}
    for lhs in t1.keys() & t2.keys():
        s1, s2 = t1[lhs], t2[lhs]
        if len(s1) >= 2 and len(s2) >= 2 and not (s1 & s2):
            if min(abs(v1 - v2) for v1 in s1 for v2 in s2) > 1:
                return True
    return False


def _check_aligned_pair_drift(
    a1: tuple,
    a2: tuple,
    *,
    min_shared_terms: int = 2,
    max_extra_terms: int = 1,
    names1: Mapping[str, str] | None = None,
    names2: Mapping[str, str] | None = None,
    num_formats: Mapping[int, str] | None = None,
) -> tuple[str, str | tuple, str | None] | None:
    """Check drift between two variable-aligned normalized trees `(a1, a2)`."""
    t1 = _conjunctive_terms(a1)
    t2 = _conjunctive_terms(a2)
    shared = t1 & t2
    only1 = t1 - t2
    only2 = t2 - t1
    names = {**(names2 or {}), **(names1 or {})}

    # Drift A3: copies sharing 2+ terms, one has an extra term
    if len(shared) >= min_shared_terms:
        # exactly one side has extra terms; both sides empty means equal trees
        extra, extra_names = (only2, names2) if not only1 else (only1, names1) if not only2 else ((), None)
        if 1 <= len(extra) <= max_extra_terms:
            # An `elif` case branch (`seg != '**' && seg == '*'`) compared against the fallback (`seg != '**' && ...`)
            # is a disjoint case refinement, not a missing term: `seg == '*'` already subsumes `seg != '**'`.
            if len(extra) == 1 and len(shared) == min_shared_terms:
                ex = next(iter(extra))
                if (
                    ex[0] == "cmp"
                    and ex[1] == "=="
                    and ex[3][0:2] == ("lit", "str")
                    and any(
                        s[0] == "cmp" and s[1] == "!=" and s[2] == ex[2] and s[3][0:2] == ("lit", "str") and s[3] != ex[3]
                        for s in shared
                    )
                ):
                    return None
            added = ", ".join(sorted(_show(e, extra_names, num_formats) for e in extra))
            return ("extra_term", f"extra/missing term: {added}", None)

    # Drift A4: copies of 2+ terms differing in one comparison on the same operand
    if len(t1) == len(t2) and len(t1) >= 2 and len(only1) == 1 and len(only2) == 1:
        e1 = next(iter(only1))
        e2 = next(iter(only2))
        if e1[0] == "cmp" and e2[0] == "cmp" and e1[2] == e2[2]:
            # Disjoint strings are separate dispatch cases, unless enough shared terms prove a copy
            # (then drift: blocking for a near value, LOW for another word) or the value is near.
            disjoint_str_eq = (
                len(shared) < min_shared_terms
                and e1[1] == e2[1]
                and e1[1] in ("==", "!=")
                and e1[3][0:2] == ("lit", "str")
                and e2[3][0:2] == ("lit", "str")
                and e1[3] != e2[3]
                and not (shared and _likely_typo(e1[3][2], e2[3][2]))
            )
            disjoint_num_eq = (
                e1[1] == e2[1]
                and e1[1] in ("==", "!=")
                and _is_num_lit(e1[3])
                and _is_num_lit(e2[3])
                and abs(e1[3][2] - e2[3][2]) > 1
            )
            literal_cmp = (
                not disjoint_str_eq
                and not disjoint_num_eq
                and e1[3][0] == "lit"
                and e2[3][0] == "lit"
                and (e1[1] != e2[1] or e1[3] != e2[3])
            )
            relational_cmp = e1[3] == e2[3] and e1[1] != e2[1]
            if literal_cmp or relational_cmp:
                # Placeholder text decides the order, so renaming a local never reorders a report
                (first, n1), (second, n2) = sorted(
                    ((e1, names1), (e2, names2)), key=lambda side: render_tree(side[0], human=True)
                )
                witness = _numeric_counterexample(first, second, n1, n2, num_formats)
                if witness is None:
                    sem = semantic_compare(first, second, names=names, num_formats=num_formats)
                    if sem is not None and sem.compact_witness is not None:
                        witness = sem.compact_witness
                return ("comparison", (first, second), witness)

        if _null_comparison_target(e1) is not None or _null_comparison_target(e2) is not None:
            target = _enum_comparison_target(e1)
            if target is not None and target == _enum_comparison_target(e2):
                first, second = sorted((e1, e2), key=render_tree)
                difference = semantic_compare(first, second, names=names, num_formats=num_formats)
                if difference is not None and not difference.equivalent:
                    return ("comparison", (first, second), difference.compact_witness)

    # Combined drift: copies sharing 2+ terms where one side both misses a term and drifts on a comparison
    if len(shared) >= min_shared_terms and sorted((len(only1), len(only2))) == [1, 2]:
        for e1 in sorted(only1, key=render_tree):
            for e2 in sorted(only2, key=render_tree):
                if e1[0] == "cmp" and e2[0] == "cmp" and e1[2] == e2[2]:
                    disjoint_str_eq = (
                        e1[1] == e2[1]
                        and e1[1] in ("==", "!=")
                        and e1[3][0:2] == ("lit", "str")
                        and e2[3][0:2] == ("lit", "str")
                        and e1[3] != e2[3]
                        and not _likely_typo(e1[3][2], e2[3][2])
                    )
                    disjoint_num_eq = (
                        e1[1] == e2[1]
                        and e1[1] in ("==", "!=")
                        and _is_num_lit(e1[3])
                        and _is_num_lit(e2[3])
                        and abs(e1[3][2] - e2[3][2]) > 1
                    )
                    literal_cmp = (
                        not disjoint_str_eq
                        and not disjoint_num_eq
                        and e1[3][0] == "lit"
                        and e2[3][0] == "lit"
                        and (e1[1] != e2[1] or e1[3] != e2[3])
                    )
                    relational_cmp = e1[3] == e2[3] and e1[1] != e2[1]
                    if literal_cmp or relational_cmp:
                        rem1 = only1 - {e1}
                        rem2 = only2 - {e2}
                        extra_term, extra_names = (
                            (next(iter(rem1)), names1) if rem1 else (next(iter(rem2)), names2)
                        )
                        extra_str = _show(extra_term, extra_names, num_formats)
                        (first, n1), (second, n2) = sorted(
                            ((e1, names1), (e2, names2)), key=lambda side: render_tree(side[0], human=True)
                        )
                        cmp_str = f"{_show(first, n1, num_formats)} vs {_show(second, n2, num_formats)}"
                        sem = semantic_compare(a1, a2, names=names, num_formats=num_formats)
                        witness = sem.compact_witness if sem is not None else _numeric_counterexample(first, second, n1, n2, num_formats)
                        return ("semantic", f"missing term: {extra_str}; comparison differs: {cmp_str}", witness)

    # Two shared terms prove a copy, with fewer an opposite term is an ordinary other branch
    if len(shared) >= min_shared_terms and len(only1) == 1 and len(only2) == 1:
        first, second = sorted((next(iter(only1)), next(iter(only2))), key=render_tree)
        if ("not", first) == second or ("not", second) == first:
            difference = semantic_compare(first, second, names=names, num_formats=num_formats)
            return ("comparison", (first, second), None if difference is None else difference.compact_witness)

    # Same argument for a swapped connective: `a or b` is routinely the separate opposite of `a and b`
    if {a1[0], a2[0]} == {"and", "or"} and len(t := frozenset(a1[1:])) > min_shared_terms and t == frozenset(a2[1:]):
        difference = semantic_compare(a1, a2, names=names, num_formats=num_formats)
        if difference is not None and not difference.equivalent:
            return ("semantic", "same terms, but 'and' in one copy and 'or' in the other", difference.compact_witness)

    # Semantic Prover Drift on aligned trees
    fp1 = semantic_fingerprint(a1)
    fp2 = semantic_fingerprint(a2)
    if fp1 is not None and fp2 is not None:
        ess1 = fp1.essential_atoms
        ess2 = fp2.essential_atoms
        shared_ess = len(ess1 & ess2)
        sym_diff_ess = len(ess1 ^ ess2)
        has_theory = bool(
            fp1.enum_literals
            or fp2.enum_literals
            or fp1.num_thresholds
            or fp2.num_thresholds
            or fp1.rel_pairs
            or fp2.rel_pairs
        )
        close = (shared_ess >= 3 and sym_diff_ess <= 1) or (shared_ess >= 2 and sym_diff_ess == 0 and has_theory)
        if close and not (
            _disjoint_strings(fp1, fp2) or _disjoint_eq_numbers(a1, a2) or _disjoint_num_ranges(fp1, fp2)
        ):
            diff = semantic_compare(a1, a2, names=names, num_formats=num_formats)
            # Copies of one rule overlap both ways. Branches such as `if tag == "add": reject` and
            # `if tag == "sub": reject` overlap only when negated: they never reject the same input.
            flip = semantic_compare(("not", a1), ("not", a2))
            if (diff is not None and not diff.equivalent and diff.jaccard >= 0.50
                    and (flip is None or flip.jaccard >= 0.50)):
                headline = (
                    f"diverges when: {diff.diff_formula}"
                    if diff.diff_formula is not None
                    else f"semantic logic drift (overlap {diff.jaccard:.0%})"
                )
                return ("semantic", headline, diff.compact_witness)

    return None


def _other_threshold(kind: str, detail) -> bool:
    """`age >= 18` vs `age >= 21`: the same bound moved far is another rule (a country, a plan).

    `>= 30` vs `> 30` or `31` is a slip at the boundary, and `< 12` vs `>= 65` are opposite ranges
    a reviewer must see; both stay blocking.
    """
    if kind != "comparison" or not isinstance(detail, tuple) or len(detail) != 2:
        return False
    terms = [t for t in detail if isinstance(t, tuple) and t[0] == "cmp" and _is_num_lit(t[3])]
    if len(terms) != 2:
        return False
    (op1, v1), (op2, v2) = ((t[1].rstrip("="), t[3][2]) for t in terms)
    return op1 == op2 in ("<", ">") and abs(v1 - v2) > 1


_RECEIVERS = frozenset({"self", "cls", "this"})


def _named_leaves(c: _EquivClass) -> frozenset[str]:
    """Fields, calls and local names a class tests; `self` and literals say nothing about the rule."""
    found: set[str] = set()
    stack: list = [c.tree]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            found.update({m.names.get(node, "") for m in c.members} if node.startswith("$") else {node})
        elif node and node[0] != "lit":
            stack.extend(node[2:] if node[0] in ("cmp", "predicate", "null_test") else node[1:])
    return frozenset(n for n in found if n.isidentifier()) - _RECEIVERS


_CONNECTIVES = frozenset({"and", "or", "not"})
_LARGE_GROUP = 25
_OPERATOR_SLOT = frozenset({"cmp", "predicate"})  # node[1] is an operator such as ">"


def _anchor_keys(tree: tuple) -> frozenset | None:
    keys: set = set()
    pending = [tree]
    while pending:
        node = pending.pop()
        if isinstance(node, tuple) and node and node[0] in _CONNECTIVES:
            pending.extend(node[1:])
            continue
        if not isinstance(node, tuple) or not has_domain_anchor(node):
            return None
        # an atom is keyed by its names; literals count only for an atom without any name
        names, literals = set(), set()
        inner = [node]
        while inner:
            part = inner.pop()
            if part[:1] == ("lit",):
                literals.add(repr(part))
                continue
            start = 2 if part and part[0] in _OPERATOR_SLOT else 1
            for element in part[start:]:
                if isinstance(element, tuple):
                    inner.append(element)
                elif not (isinstance(element, str) and element.startswith("$")):
                    names.add(repr(element))
        keys |= names or literals
    return frozenset(keys)


def _likely_typo(first: str, second: str) -> bool:
    """`"pending"` vs `"pendng"`: one slip in a long word; `"pending"` vs `"sending"` are two words."""
    if min(len(first), len(second)) < 5:
        return False
    letters = [re.sub(r"\d", "", text) for text in (first, second)]
    if letters[0] == letters[1]:  # "item1" vs "item2" are numbered cases, not a slip
        return False
    return _edit_distance(first.lower(), second.lower(), 1) <= 1


def _near_value(first: str, second: str) -> bool:
    """In copies that share the rest of the rule: a slip, or other digits (`"SAVE10"` vs `"SAVE20"`)."""
    letters = [re.sub(r"\d", "", text) for text in (first, second)]
    return bool(letters[0]) and letters[0] == letters[1] or _likely_typo(first, second)


_KEYBOARD = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
_NEAR_KEYS = {
    key: {
        other
        for r, line in enumerate(_KEYBOARD) for c, other in enumerate(line)
        if abs(r - row) <= 1 and abs(c - col) <= 1 and other != key
    }
    for row, keys in enumerate(_KEYBOARD) for col, key in enumerate(keys)
}


def _substitution(a: str, b: str) -> int:
    # a slip hits a neighbouring key; `pending` vs `sending` are two words, not a typo
    if a == b:
        return 0
    return 1 if b in _NEAR_KEYS.get(a, ()) else 3


def _edit_distance(a: str, b: str, limit: int) -> int:
    """Typo distance: insertions, deletions, swaps of neighbours (`pakced`) and slips to a nearby key."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before, row = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        current = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            current[j] = min(row[j] + 1, current[j - 1] + 1, row[j - 1] + _substitution(a[i - 1], b[j - 1]))
            if before is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                current[j] = min(current[j], before[j - 2] + 1)
        if min(current) > limit:
            return limit + 1
        before, row = row, current
    return row[-1]


def _weak_edge(kind: str, detail) -> bool:
    """Drift that may be a separate case: copies that differ only in a string that is another word."""
    if kind != "comparison" or not isinstance(detail, tuple) or len(detail) != 2:
        return False
    first, second = detail
    strings = [term[3] for term in (first, second)
               if isinstance(term, tuple) and term[0] == "cmp" and term[3][0:2] == ("lit", "str")]
    return len(strings) == 2 and not _near_value(strings[0][2], strings[1][2])


# Fields and calls that inspect the shape of data rather than a business fact.
_SHAPE_CALLS = frozenset({"isinstance", "issubclass", "callable", "hasattr", "len", "type", "id"})
_SHAPE_FIELDS = frozenset({"type", "kind", "tag", "__class__", "length"})
_HTTP_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"})


def _http_dispatch_only(item: _NormItem) -> bool:
    """A path selected only by HTTP method says nothing about the operation it performs."""
    for term in _conjunctive_terms(item.norm_tree):
        if term[:2] not in (("cmp", "=="), ("cmp", "!=")):
            return False
        field, method = term[2:]
        if field[:1] != ("attr",) or field[2] != "method" or method[:2] != ("lit", "str"):
            return False
        receiver = field[1]
        if receiver[:1] != ("var",) or item.names.get(receiver[1]) not in {"request", "req"}:
            return False
        if method[2] not in _HTTP_METHODS:
            return False
    return True


_CALL_TAGS = frozenset({"call", "optional_call"})


def _is_shape_call(node: tuple) -> bool:
    if node[0] not in _CALL_TAGS:
        return False
    fn = node[1]
    return (isinstance(fn, str) and fn in _SHAPE_CALLS) or fn == ("attr", ("sym", "Array"), "isArray")


def _shape_only(tree) -> bool:
    """`node.type == "if_statement"`, `isinstance(x, bytes)`, `Array.isArray(x)`, `typeof x == 'object'`: plumbing."""
    pending = [tree]
    while pending:
        node = pending.pop()
        if not is_node(node):
            continue
        tag = node[0]
        if tag in ("and", "or", "not"):
            pending.extend(node[1:])
            continue
        if tag == "null_test" or tag == "lit" or (isinstance(tag, str) and tag.startswith("$")):
            continue
        if tag == "opaque" and isinstance(node[1], str) and node[1].strip().startswith("typeof "):
            continue
        if tag in ("cmp", "predicate"):
            pending.extend(node[2:])
            continue
        if _is_shape_call(node):
            continue
        if tag in ("attr", "optional_attr") and node[2] in _SHAPE_FIELDS:
            continue
        return False
    return True


def _is_type_check(term: tuple) -> bool:
    """True when a single term is purely a runtime type/length inspection (e.g. `isinstance(...)`, `len(x) > 1`)."""
    node = term[1] if is_node(term) and term[0] == "not" else term
    if not is_node(node):
        return False
    if _is_shape_call(node):
        return True
    if node[0] == "cmp":
        lhs = node[2]
        if is_node(lhs) and (
            _is_shape_call(lhs)
            or (lhs[0] == "opaque" and str(lhs[1]).strip().startswith("typeof "))
        ):
            return True
    return False


def _is_bare_var_term(term: tuple) -> bool:
    node = term[1] if is_node(term) and term[0] == "not" else term
    return _is_var(node)


def _weak_shape_drift(kind: str, a1: tuple, a2: tuple) -> bool:
    """Advisory (LOW) when a drifted pair leans on a runtime type/length check (`isinstance`, `len`, `typeof`)
    or a bare local flag in `extra_term`, leaving fewer than 2 strong domain terms shared."""
    t1, t2 = _conjunctive_terms(a1), _conjunctive_terms(a2)
    shared = t1 & t2
    if not shared:
        return False
    type_shared = [t for t in shared if _is_type_check(t)]
    non_type_shared = [t for t in shared if not _is_type_check(t)]
    if type_shared and len(non_type_shared) < 2:
        return True
    if kind == "extra_term":
        extra = (t1 - t2) | (t2 - t1)
        if extra and all(_is_type_check(t) for t in extra) and len(non_type_shared) < 2:
            return True
        if any(_is_bare_var_term(t) for t in shared) and len([t for t in non_type_shared if not _is_bare_var_term(t)]) < 2:
            return True
    return False


_LOCAL_LEAF = re.compile(r"^[\w\s<>=!%+\-*/]+$")


def _context_only(frags: Sequence[Fragment]) -> bool:
    """Copies whose own tests are different single locals (`lineno > 0` / `tono > 0`) under the same ifs."""
    texts = {f.text for f in frags}
    if len(texts) < 2:
        return False
    for text in texts:
        leaf = text.strip()
        if not _LOCAL_LEAF.match(leaf) or re.search(r"\b(and|or)\b|&&|\|\|", leaf):
            return False
    return True


def _branch_field(fragment: Fragment) -> tuple[str, str] | None:
    if fragment.language != "python" or fragment.decision != "branch" or fragment.tree[0] != "and":
        return None
    # The Python adapter places the editable branch condition after the enclosing tests.
    leaf = fragment.tree[-1]
    if isinstance(leaf, tuple) and leaf[:1] == ("not",):
        leaf = leaf[1]
    if not isinstance(leaf, tuple) or leaf[:1] != ("attr",) or not isinstance(leaf[1], str):
        return None
    receiver = dict(fragment.bindings).get(leaf[1])
    return (leaf[2], receiver) if receiver else None


def _uncertain_branch_drift(left: _EquivClass, right: _EquivClass) -> bool:
    if len(left.members) != 1 or len(right.members) != 1:
        return False
    first = _branch_field(left.members[0].fragment)
    second = _branch_field(right.members[0].fragment)
    return first is not None and second is not None and first[0] == second[0] and first[1] != second[1]


_COMPARISON_METHODS = frozenset({"__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__"})
_ONE_FUNCTION_LINES = 100


def _pair_drift(
    c1: _EquivClass,
    c2: _EquivClass,
    *,
    min_shared_terms: int = 2,
    max_extra_terms: int = 1,
) -> tuple[str, str | tuple, str | None, tuple, tuple, dict[str, str], dict[int, str]] | None:
    """Return `(kind, detail, witness, aligned_t1, aligned_t2, names, num_formats)` if drifted."""
    if c1.operands.isdisjoint(c2.operands):
        return None
    marks = shared_attribute_marks(c1.tree, c2.tree)
    num_formats = {**c2.hex_formats, **c1.hex_formats}
    for a1, a2, rename1, rename2 in _iter_var_alignments(c1.tree, c2.tree):
        names1 = marks | {rename1.get(var, var): name for var, name in c1.names.items()}
        names2 = marks | {rename2.get(var, var): name for var, name in c2.names.items()}
        res = _check_aligned_pair_drift(
            a1,
            a2,
            min_shared_terms=min_shared_terms,
            max_extra_terms=max_extra_terms,
            names1=names1,
            names2=names2,
            num_formats=num_formats,
        )
        if res is not None:
            return (res[0], res[1], res[2], a1, a2, {**names2, **names1}, num_formats)
    return None


def _is_field_test(term: tuple) -> bool:
    if term[0] == "not":
        term = term[1]
    if term[0] in ("cmp", "null_test"):
        term = term[2]
    return term[0] == "attr"


def _has_literal_cmp(terms: Iterable[tuple]) -> bool:
    return any(t[0] == "cmp" and len(t) == 4 and t[3][0] == "lit" for t in terms)


def _distinct_call_decisions(c1: _EquivClass, c2: _EquivClass) -> bool:
    d1 = {m.fragment.decision for m in c1.members}
    d2 = {m.fragment.decision for m in c2.members}
    return d1.isdisjoint(d2) and all(d.startswith("call ") for d in d1 | d2)


def _inverted_flag(c1: _EquivClass, c2: _EquivClass, *, require_literal_cmp: bool = False):
    # two-term rules share only one term, so either copies outvote the odd one or cross-file rules share a literal comparison
    if require_literal_cmp:
        if _distinct_call_decisions(c1, c2):
            return None
    elif {m.fragment.decision for m in c1.members}.isdisjoint(m.fragment.decision for m in c2.members):
        return None
    drift = _pair_drift(c1, c2, min_shared_terms=1)
    if drift is None or drift[0] != "comparison":
        return None
    first, second = drift[1]
    t1, t2 = _conjunctive_terms(drift[3]), _conjunctive_terms(drift[4])
    opposite = ("not", first) == second or ("not", second) == first
    if not (opposite and len(t1) == len(t2) == 2 and all(map(_is_field_test, t1 | t2))):
        return None
    if require_literal_cmp and not _has_literal_cmp(t1 | t2):
        return None
    return drift


def _swapped_two_term_connective(c1: _EquivClass, c2: _EquivClass):
    """Cross-file 2-term rule with a literal comparison where `and` was swapped with `or`."""
    if _distinct_call_decisions(c1, c2):
        return None
    if {c1.tree[0], c2.tree[0]} != {"and", "or"} or len(c1.tree) != 3 or len(c2.tree) != 3:
        return None
    marks = shared_attribute_marks(c1.tree, c2.tree)
    num_formats = {**c2.hex_formats, **c1.hex_formats}
    for a1, a2, rename1, rename2 in _iter_var_alignments(c1.tree, c2.tree):
        terms1 = frozenset(a1[1:])
        if len(terms1) != 2 or terms1 != frozenset(a2[1:]):
            continue
        if not (all(_is_field_test(t) for t in terms1) and _has_literal_cmp(terms1)):
            continue
        names1 = marks | {rename1.get(var, var): name for var, name in c1.names.items()}
        names2 = marks | {rename2.get(var, var): name for var, name in c2.names.items()}
        names = {**names2, **names1}
        difference = semantic_compare(a1, a2, names=names, num_formats=num_formats)
        if difference is not None and not difference.equivalent:
            return (
                "semantic",
                "same terms, but 'and' in one copy and 'or' in the other",
                difference.compact_witness,
                a1,
                a2,
                names,
                num_formats,
            )
    return None


def _sites(items: Iterable[_NormItem], limit: int = 3) -> str:
    locs = list(dict.fromkeys(f"{m.fragment.loc.file}:{m.fragment.loc.start_line}" for m in items))
    shown = ", ".join(locs[:limit])
    return f"{shown} +{len(locs) - limit} more" if len(locs) > limit else shown


def _term_index(items: Sequence[_NormItem]) -> dict[str, set[int]]:
    index: dict[str, set[int]] = {}
    for position, item in enumerate(items):
        for term in _conjunctive_terms(item.norm_tree):
            index.setdefault(render_tree(term, human=True), set()).add(position)
    return index


def _copies_on_each_side(
    items: Sequence[_NormItem], index: Mapping[str, set[int]], first: tuple, second: tuple,
) -> tuple[list[_NormItem], list[_NormItem]]:
    near, far = (index.get(render_tree(term, human=True), set()) for term in (first, second))
    return [items[i] for i in sorted(near - far)], [items[i] for i in sorted(far - near)]


def _stable_finding_id(group_keys: Iterable[str]) -> str:
    """Stable hash of the sorted set of canonical normalized forms in the group."""
    payload = "\n".join(sorted(set(group_keys))).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def _rule_sites(items: Iterable[_NormItem]) -> list[_NormItem]:
    def home(item: _NormItem) -> tuple[str, str]:
        return item.fragment.loc.file, item.fragment.symbol

    items = list(items)
    stated = {home(m) for m in items if m.fragment.decision != "loop"}
    # a loop condition is a copy only of a rule stated in another function
    kept = [m for m in items if m.fragment.decision != "loop" or stated - {home(m)}]
    # sibling asserts differ only in local names, which normalization erases
    asserts = {home(m): m for m in kept if m.fragment.decision == "assert"}
    kept = [m for m in kept if m.fragment.decision != "assert" or asserts[home(m)] is m]
    # a condition and a narrower part of itself are one site, not two copies
    return [m for m in kept if not any(
        m.fragment.symbol and home(o) == home(m) and _covers(o.fragment, m.fragment)
        and not _covers(m.fragment, o.fragment) for o in kept)]


def _covers(outer: Fragment, inner: Fragment) -> bool:
    return outer.loc.start_line <= inner.loc.start_line and inner.loc.end_line <= outer.loc.end_line


def _built_on_each_other(left: _EquivClass, right: _EquivClass) -> bool:
    return any(
        a.symbol and (a.loc.file, a.symbol) == (b.loc.file, b.symbol) and (_covers(a, b) or _covers(b, a))
        for a in (m.fragment for m in left.members)
        for b in (m.fragment for m in right.members)
    )


def detect(
    fragments: Sequence[Fragment],
    min_terms: int = 2,
    *,
    ignored_ids: set[str] | frozenset[str] = frozenset(),
    previous: Mapping[Fragment, str] | None = None,
    coverage: dict[str, int] | None = None,
    notes: list[str] | None = None,
) -> list[Finding]:
    """Group duplicates (RD001) and find drift (RD002). Stage 1 (A2), stage 2 (A3, A4), stage 3 (A5, A6)."""
    # 1. Normalize and filter by min_terms (applied last per Plan L141) and domain anchor (A7)
    eligible: list[_NormItem] = []
    # A one-term early exit is too weak to be a rule on its own, but it can be a copy of a
    # copied rule that lost a term (`if (!o.ready) return false;` next to two full copies).
    partial: set[Fragment] = set()
    for frag in fragments:
        if frag.symbol.rsplit(".", 1)[-1] in _COMPARISON_METHODS:
            continue  # `__lt__` and `__le__` compare the same fields with different operators by design
        try:
            norm_tree, names = normalize_with_names(frag)
            if not norm_tree:
                continue
            if count_terms(norm_tree) < min_terms:
                if frag.form != "reject" or count_terms(norm_tree) != min_terms - 1:
                    continue
                partial.add(frag)
            if not has_domain_anchor(norm_tree):
                continue
            canonical = render_tree(norm_tree)
            sem_fp = semantic_fingerprint(norm_tree)
        except RecursionError:
            if notes is not None:
                notes.append(f"{CRITICAL}{frag.loc.file}:{frag.loc.start_line}: condition nested too deeply, not analysed")
            continue
        # Skip vacuous tautologies/contradictions (0 essential atoms)
        if sem_fp is not None and len(sem_fp.essential_atoms) == 0:
            continue
        if sem_fp is None and notes is not None:
            notes.append(f"{frag.loc.file}:{frag.loc.start_line}: semantic fingerprint unavailable, structural comparison used")
        sem_key = sem_fp.key() if sem_fp is not None else canonical
        eligible.append(
            _NormItem(
                fragment=frag,
                norm_tree=norm_tree,
                names=names,
                canonical=canonical,
                sem_key=sem_key,
                sem_fp=sem_fp,
            )
        )

    if coverage is not None:
        coverage["eligible"] = len(eligible)
    if not eligible:
        return []

    # 2. Group semantically identical expressions per language (Plan L31: no cross-language matching)
    by_key: dict[tuple[str, str], list[_NormItem]] = {}
    for item in eligible:
        by_key.setdefault((item.fragment.language, item.sem_key), []).append(item)

    classes: list[_EquivClass] = []
    for lang, gkey in sorted(by_key):
        # an exit chain can mean the same as its last exit, which is one site and not two
        sites = {(m.fragment.loc, m.fragment.span): m for m in by_key[(lang, gkey)]}
        members = tuple(sorted(_rule_sites(sites.values()), key=lambda m: _frag_sort_key(m.fragment)))
        if not members:
            continue
        # Pick the shortest canonical tree as clean representative (e.g. flat over expanded)
        rep = min(members, key=lambda m: (len(m.canonical), m.canonical))
        classes.append(
            _EquivClass(
                language=lang,
                group_key=gkey,
                canonical=rep.canonical,
                tree=rep.norm_tree,
                names=rep.names,
                hex_formats=_extract_hex_formats([m.fragment for m in members]),
                terms=_conjunctive_terms(rep.norm_tree),
                sem_fp=rep.sem_fp,
                operands=_operand_keys(rep.norm_tree),
                members=members,
            )
        )

    # 3. Connect drifted equivalence classes within the same language
    prior_groups = [
        {previous[m.fragment] for m in c.members if m.fragment in previous} for c in classes
    ] if previous else []
    decisions = [{m.fragment.decision for m in c.members} for c in classes]
    homes = [{(m.fragment.loc.file, m.fragment.symbol) for m in c.members} for c in classes]
    weak = [all(m.fragment in partial for m in c.members) for c in classes]
    leaves = [_named_leaves(c) for c in classes]
    attached: set[int] = set()
    anchors = [_anchor_keys(c.tree) for c in classes]
    uf = _UnionFind(len(classes))
    edge_diffs: dict[tuple[int, int], tuple[str, str | tuple, str | None]] = {}
    weak_edges: set[tuple[int, int]] = set()
    uncertain_branches: set[tuple[int, int]] = set()
    edge_pairs: dict[tuple[int, int], tuple[tuple, tuple, dict[str, str], dict[int, str]]] = {}
    for i in range(len(classes)):
        for j in range(i + 1, len(classes)):
            if classes[i].language != classes[j].language:
                continue
            # in a large family a pair already connected adds no copy, only quadratic report lines
            if uf.find(i) == uf.find(j) and uf.size(i) > _LARGE_GROUP:
                continue
            left, right = classes[i], classes[j]
            shared_history = bool(prior_groups and prior_groups[i] & prior_groups[j])
            # every drift kind needs a shared term, so trees naming nothing in common are skipped
            unrelated = anchors[i] is not None and anchors[j] is not None and anchors[i].isdisjoint(anchors[j])
            if unrelated and not shared_history:
                continue
            # Different branches of one function are not copies of one rule: they share the
            # enclosing if, and the author sees them side by side.
            if not shared_history and len(homes[i] | homes[j]) == 1 and next(iter(homes[i]))[1]:
                continue
            if not shared_history and _built_on_each_other(left, right):
                continue
            # `offset < 0` and `value < 0` match once locals become placeholders, and so do
            # `not self._closing` and `self._closing and not self._buffer`: copies of one rule
            # share at least two names (fields, calls or locals).
            if not shared_history and len(leaves[i] & leaves[j]) < 2:
                continue
            if weak[i] or weak[j]:
                rule = j if weak[i] else i
                part = i if weak[i] else j
                # only next to a rule already copied into other functions, and only once
                if weak[rule] or part in attached or len(homes[rule]) < 2 or homes[rule] & homes[part]:
                    continue
                drift = _pair_drift(left, right, min_shared_terms=1)
                if drift is None or drift[0] != "extra_term":
                    continue
                attached.add(part)
            # Distinct observed actions alone give no evidence of a shared operation.
            else:
                drift = _pair_drift(left, right)
                fewer, more = sorted((len(homes[i]), len(homes[j])))
                files_i = {m.fragment.loc.file for m in left.members}
                files_j = {m.fragment.loc.file for m in right.members}
                cross_file = files_i.isdisjoint(files_j)
                if drift is None and not homes[i] & homes[j]:
                    if fewer == 1 < more:
                        drift = _inverted_flag(left, right)
                    elif cross_file and fewer == 1 and more == 1:
                        drift = _inverted_flag(left, right, require_literal_cmp=True)
                if drift is None and cross_file and not homes[i] & homes[j]:
                    drift = _swapped_two_term_connective(left, right)
            if drift and not shared_history and decisions[i].isdisjoint(decisions[j]) and all(
                d.startswith("call ") for d in decisions[i] | decisions[j]
            ):
                if notes is not None:
                    sites = [m.fragment for c in (left, right) for m in c.members]
                    where = ", ".join(f"{f.loc.file}:{f.loc.start_line} ({f.decision})" for f in sites)
                    notes.append(f"similar conditions control distinct actions: {where}")
                continue
            if drift is None and shared_history and len(left.names) <= 1 and len(right.names) <= 1:
                names = {**right.names, **left.names}
                num_formats = {**right.hex_formats, **left.hex_formats}
                difference = semantic_compare(left.tree, right.tree, names=names, num_formats=num_formats)
                if difference is not None and difference.compact_witness:
                    drift = ("history", "These conditions matched in the base revision.",
                             difference.compact_witness, left.tree, right.tree, names, num_formats)
            if drift is not None:
                uf.union(i, j)
                # copies that matched in the base revision drifted, whatever the new number
                if (
                    (not shared_history and _other_threshold(drift[0], drift[1]))
                    or _weak_edge(drift[0], drift[1])
                    or (not shared_history and _weak_shape_drift(drift[0], drift[3], drift[4]))
                ):
                    weak_edges.add((i, j))
                if drift[0] == "extra_term" and not shared_history and _uncertain_branch_drift(left, right):
                    weak_edges.add((i, j))
                    uncertain_branches.add((i, j))
                edge_diffs[(i, j)] = (drift[0], drift[1], drift[2])
                edge_pairs[(i, j)] = (drift[3], drift[4], drift[5], drift[6])

    components: dict[int, list[int]] = {}
    for idx in range(len(classes)):
        components.setdefault(uf.find(idx), []).append(idx)

    # 4. Build Findings
    findings: list[Finding] = []
    for comp_indices in components.values():
        if all(weak[idx] for idx in comp_indices):
            continue
        comp_items: list[_NormItem] = []
        group_keys: list[str] = []
        for idx in comp_indices:
            comp_items.extend(classes[idx].members)
            group_keys.append(classes[idx].group_key)

        comp_items.sort(key=lambda m: _frag_sort_key(m.fragment))
        frags = [m.fragment for m in comp_items]

        distinct_sites = {
            (
                f.loc.file,
                f.loc.start_line,
                f.loc.end_line,
                f.span[0],
                f.span[1],
            )
            for f in frags
        }
        edits_required = len(distinct_sites)
        if edits_required < 2:
            continue
        tracked = bool(previous) and any(f in previous for f in frags)
        # Branches of one function that differ only in a local (`if spaces:` / `if tabs:`) look
        # equal once locals become placeholders; like drift between branches, they are not copies.
        home = {(f.loc.file, f.symbol) for f in frags}
        # a symbol is a bare name: two classes in one file may both have `get_tokens`, so the
        # sites must also be close to count as one function
        lines = [f.loc.start_line for f in frags]
        one_function = len(home) == 1 and next(iter(home))[1] and max(lines) - min(lines) <= _ONE_FUNCTION_LINES
        if not tracked and ((one_function and len({f.text for f in frags}) > 1) or _context_only(frags)):
            continue

        is_drift = len(comp_indices) > 1

        differences: list[str] = []
        if is_drift:
            comp_set = set(comp_indices)
            total_copies = len(comp_items)

            headlines: dict[str, str] = {}
            witnesses: set[str] = set()
            comparisons: dict[tuple[str, str], tuple[list[_NormItem], list[_NormItem]]] = {}
            term_index = _term_index(comp_items)
            for (i, j), (kind, detail, witness) in sorted(edge_diffs.items()):
                if not (i in comp_set and j in comp_set):
                    continue
                if kind == "extra_term":
                    label = detail.removeprefix("extra/missing term: ")
                    t_a, t_b, names, num_formats = edge_pairs[(i, j)]
                    extra = _conjunctive_terms(t_a) ^ _conjunctive_terms(t_b)
                    # Copies name their locals differently, so terms match on placeholder text
                    key = ", ".join(sorted(render_tree(term, human=True) for term in extra))
                    per_copy_counts = [
                        sum(1 for term in _conjunctive_terms(m.norm_tree) if render_tree(term, human=True) == key)
                        for m in comp_items
                    ]
                    max_cnt = max(per_copy_counts, default=0)
                    present_cnt = sum(1 for c in per_copy_counts if c == max_cnt)
                    if max_cnt > 0 and present_cnt < total_copies:
                        absent_s = _sites(m for m, c in zip(comp_items, per_copy_counts) if c < max_cnt)
                        headlines.setdefault(
                            key,
                            f"missing term: {label} (absent in {absent_s}; present in {present_cnt} of {total_copies} copies)",
                        )
                    else:
                        headlines.setdefault(key, detail)
                    sem = semantic_compare(t_a, t_b, names=names, num_formats=num_formats)
                    if sem is not None:
                        witness = sem.compact_witness
                elif kind == "comparison":
                    t_a, _, names, num_formats = edge_pairs[(i, j)]
                    first, second = detail
                    near, far = classes[i].members, classes[j].members
                    if first not in _conjunctive_terms(t_a):
                        near, far = far, near
                    sides = comparisons.setdefault(
                        (_show(first, names, num_formats), _show(second, names, num_formats)),
                        ([], []),
                    )
                    both = _copies_on_each_side(comp_items, term_index, first, second)
                    for side, pair, found in zip(sides, (near, far), both):
                        side.extend((*pair, *found))
                else:
                    ends = sorted(
                        (classes[i].members, classes[j].members), key=lambda m: _frag_sort_key(m[0].fragment)
                    )
                    headline = f"{detail} [{_sites(ends[0])} vs {_sites(ends[1])}]"
                    headlines.setdefault(headline, headline)
                if witness is not None:
                    witnesses.add(f"witness: {witness}")

            for shown, sides in comparisons.items():
                copies = (_sites(sorted(side, key=lambda m: _frag_sort_key(m.fragment))) for side in sides)
                headline = "comparison differs: " + " vs ".join(f"{s} ({c})" for s, c in zip(shown, copies))
                headlines.setdefault(headline, headline)

            # Put crisp human-readable headlines first, compact witness entries after (for JSON/HTML/agents)
            differences = sorted(headlines.values()) + sorted(witnesses)

        rule = "RD002" if is_drift else "RD001"
        finding_risk = risk_mod.for_rule(rule)
        comp_edges = [edge for edge in edge_diffs if edge[0] in comp_indices and edge[1] in comp_indices]
        # Reported, but not blocking: copies that differ only in another word, and checks of
        # data shape (types, lengths, None) rather than of a business fact.
        if (is_drift and comp_edges and all(edge in weak_edges for edge in comp_edges)) or all(
                _shape_only(classes[idx].tree) for idx in comp_indices):
            finding_risk = "LOW"
        routing_only = not is_drift and all(_http_dispatch_only(item) for item in comp_items)
        if routing_only:
            finding_risk = "LOW"
        finding_id = _stable_finding_id(group_keys)
        ignored = finding_id in ignored_ids
        diff_tuple = tuple(differences)
        hint = build_hint(
            rule=rule,
            fragments=frags,
            difference=diff_tuple,
        )
        if routing_only:
            hint = "Review the operations behind these HTTP method checks before sharing their conditions."
        elif finding_risk == "LOW" and uncertain_branches.intersection(comp_edges):
            hint = "Review whether these branches operate on the same entity before aligning their conditions."

        findings.append(
            Finding(
                id=finding_id,
                rule=rule,
                risk=finding_risk,
                locations=tuple(frags),
                difference=diff_tuple,
                edits_required=edits_required,
                hint=hint,
                ignored=ignored,
            )
        )

    findings.sort(key=lambda f: (-RISK_ORDER[f.risk], f.rule, f.id))
    return findings
