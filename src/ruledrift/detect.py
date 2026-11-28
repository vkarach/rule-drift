"""Duplicate and drift detection over normalized Fragments (Stage 1 A2, Stage 2 A3/A4, Stage 3 A6).

- RD001 (risk from risk.for_rule): identical canonical rule defined in 2+ places.
- RD002 (risk from risk.for_rule): drifted copies sharing 2+ terms (extra/missing term)
  OR 2+ term copies differing in one comparison on the same operand (with directional
  deterministic counterexample witness).
- RD003 (risk from risk.for_rule): when `--base` changed_lines is provided and a patch
  adds a new copy of an already-existing rule.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from . import risk as risk_mod
from .hints import build_hint
from .model import RISK_ORDER, Finding, Fragment, Location, Risk
from .normalize import count_terms, normalize, render_tree


@dataclass(frozen=True)
class _NormItem:
    fragment: Fragment
    norm_tree: tuple
    canonical: str


@dataclass(frozen=True)
class _EquivClass:
    canonical: str
    tree: tuple
    terms: frozenset[tuple]
    members: tuple[_NormItem, ...]


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def _risk_for_rule(rule: str) -> Risk:
    """Delegate risk lookup to Dev C's `risk.for_rule(rule)` once available."""
    for_rule = getattr(risk_mod, "for_rule", None)
    if callable(for_rule):
        return for_rule(rule)
    return "HIGH" if rule == "RD002" else "MEDIUM"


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


def _is_numeric_lit(node: tuple) -> bool:
    return len(node) == 3 and node[0] == "lit" and node[1] in ("int", "float")


def _eval_cmp(op: str, x: float, rhs: float) -> bool:
    if op == "==":
        return x == rhs
    if op == "!=":
        return x != rhs
    if op == "<":
        return x < rhs
    if op == "<=":
        return x <= rhs
    if op == ">":
        return x > rhs
    if op == ">=":
        return x >= rhs
    return False


def _fmt_num(val: float) -> str:
    return str(int(val)) if float(val).is_integer() else f"{val:g}"


def _numeric_counterexample(c1: tuple, c2: tuple) -> str | None:
    """Deterministically find a clean numeric witness showing exact divergence direction."""
    if not (_is_numeric_lit(c1[3]) and _is_numeric_lit(c2[3])):
        return None
    v1 = float(c1[3][2])
    v2 = float(c2[3][2])
    lo, hi = min(v1, v2), max(v1, v2)

    candidates: list[float] = [v1, v2]
    if lo != hi:
        int_mid = int(lo) + 1
        if lo < int_mid < hi:
            candidates.append(float(int_mid))
        candidates.append((lo + hi) / 2.0)
    candidates.extend([lo - 1.0, hi + 1.0, lo - 0.5, hi + 0.5])

    s1 = render_tree(c1, human=True)
    s2 = render_tree(c2, human=True)
    lhs = render_tree(c1[2], human=True)

    for cand in candidates:
        r1 = _eval_cmp(c1[1], cand, v1)
        r2 = _eval_cmp(c2[1], cand, v2)
        if r1 != r2:
            passes = s1 if r1 else s2
            fails = s2 if r1 else s1
            return f"{lhs} = {_fmt_num(cand)}: satisfies '{passes}', fails '{fails}'"
    return None


def _pair_drift(
    t1: frozenset[tuple],
    t2: frozenset[tuple],
    *,
    min_shared_terms: int = 2,
    max_extra_terms: int = 1,
) -> tuple[str, str] | None:
    """Return (kind, description) if term sets t1 and t2 represent drifted copies."""
    shared = t1 & t2
    only1 = t1 - t2
    only2 = t2 - t1

    # Drift A3: copies sharing 2+ terms, one has an extra term
    if len(shared) >= min_shared_terms:
        if len(only1) == 0 and 1 <= len(only2) <= max_extra_terms:
            added = ", ".join(sorted(render_tree(e, human=True) for e in only2))
            return ("extra_term", f"extra/missing term: {added}")
        if len(only2) == 0 and 1 <= len(only1) <= max_extra_terms:
            added = ", ".join(sorted(render_tree(e, human=True) for e in only1))
            return ("extra_term", f"extra/missing term: {added}")

    # Drift A4: copies of 2+ terms differing in one comparison on the same operand
    if len(t1) == len(t2) and len(t1) >= 2 and len(only1) == 1 and len(only2) == 1:
        e1 = next(iter(only1))
        e2 = next(iter(only2))
        if (
            e1[0] == "cmp"
            and e2[0] == "cmp"
            and e1[2] == e2[2]
            and e1[3][0] == "lit"
            and e2[3][0] == "lit"
            and (e1[1] != e2[1] or e1[3] != e2[3])
        ):
            s1, s2 = sorted((render_tree(e1, human=True), render_tree(e2, human=True)))
            ordered_e1, ordered_e2 = (e1, e2) if render_tree(e1, human=True) <= render_tree(e2, human=True) else (e2, e1)
            witness = _numeric_counterexample(ordered_e1, ordered_e2)
            if witness is not None:
                return ("comparison", f"comparison differs: {s1} vs {s2} (e.g. {witness})")
            return ("comparison", f"comparison differs: {s1} vs {s2}")

    return None


def _stable_finding_id(canonicals: Iterable[str]) -> str:
    """Stable hash of the sorted set of canonical normalized forms in the group."""
    payload = "\n".join(sorted(set(canonicals))).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def _loc_touched(loc: Location, changed_lines: Mapping[str, set[int]]) -> bool:
    lines = changed_lines.get(loc.file)
    if not lines:
        return False
    return any(line in lines for line in range(loc.start_line, loc.end_line + 1))


def detect(
    fragments: Sequence[Fragment],
    min_terms: int = 2,
    *,
    ignored_ids: set[str] | frozenset[str] = frozenset(),
    changed_lines: Mapping[str, set[int]] | None = None,
) -> list[Finding]:
    """Group duplicates and find drift. Stage 1 (A2), stage 2 (A3, A4), stage 3 (A5, A6)."""
    # 1. Normalize and filter by min_terms (applied last per Plan L141)
    eligible: list[_NormItem] = []
    for frag in fragments:
        norm_tree = normalize(frag)
        if not norm_tree or count_terms(norm_tree) < min_terms:
            continue
        eligible.append(
            _NormItem(
                fragment=frag,
                norm_tree=norm_tree,
                canonical=render_tree(norm_tree),
            )
        )

    if not eligible:
        return []

    # 2. Group identical canonical expressions
    by_canonical: dict[str, list[_NormItem]] = {}
    for item in eligible:
        by_canonical.setdefault(item.canonical, []).append(item)

    classes: list[_EquivClass] = []
    for canonical in sorted(by_canonical):
        members = tuple(sorted(by_canonical[canonical], key=lambda m: _frag_sort_key(m.fragment)))
        tree = members[0].norm_tree
        classes.append(
            _EquivClass(
                canonical=canonical,
                tree=tree,
                terms=_conjunctive_terms(tree),
                members=members,
            )
        )

    # 3. Connect drifted equivalence classes
    uf = _UnionFind(len(classes))
    edge_diffs: dict[tuple[int, int], str] = {}
    for i in range(len(classes)):
        for j in range(i + 1, len(classes)):
            drift = _pair_drift(classes[i].terms, classes[j].terms)
            if drift is not None:
                uf.union(i, j)
                edge_diffs[(i, j)] = drift[1]

    components: dict[int, list[int]] = {}
    for idx in range(len(classes)):
        components.setdefault(uf.find(idx), []).append(idx)

    # 4. Build Findings
    findings: list[Finding] = []
    for comp_indices in components.values():
        comp_items: list[_NormItem] = []
        canonicals: list[str] = []
        for idx in comp_indices:
            comp_items.extend(classes[idx].members)
            canonicals.append(classes[idx].canonical)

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

        is_drift = len(comp_indices) > 1

        differences: list[str] = []
        if is_drift:
            comp_set = set(comp_indices)
            raw_diffs = {
                detail
                for (i, j), detail in edge_diffs.items()
                if i in comp_set and j in comp_set
            }
            term_counts: dict[tuple, int] = {}
            total_copies = len(comp_items)
            for item in comp_items:
                for term in _conjunctive_terms(item.norm_tree):
                    term_counts[term] = term_counts.get(term, 0) + 1

            enriched: set[str] = set()
            for diff in raw_diffs:
                if diff.startswith("extra/missing term: "):
                    label = diff.removeprefix("extra/missing term: ")
                    matched_cnt = None
                    for term, cnt in term_counts.items():
                        if render_tree(term, human=True) == label:
                            matched_cnt = cnt
                            break
                    if matched_cnt is not None and matched_cnt < total_copies:
                        enriched.add(
                            f"missing term: {label} (present in {matched_cnt} of {total_copies} copies)"
                        )
                    else:
                        enriched.add(diff)
                else:
                    enriched.add(diff)
            differences = sorted(enriched)

        touched_mask: list[bool] | None = None
        introduced = False
        if changed_lines is not None:
            touched_mask = [_loc_touched(f.loc, changed_lines) for f in frags]
            introduced = any(touched_mask)

        if is_drift:
            rule = "RD002"
        elif touched_mask is not None and any(touched_mask) and not all(touched_mask):
            rule = "RD003"
        else:
            rule = "RD001"

        finding_risk = _risk_for_rule(rule)
        finding_id = _stable_finding_id(canonicals)
        ignored = finding_id in ignored_ids
        diff_tuple = tuple(differences)
        hint = build_hint(
            rule=rule,
            fragments=frags,
            difference=diff_tuple,
            touched_mask=touched_mask,
        )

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
                introduced_by_patch=introduced,
            )
        )

    findings.sort(key=lambda f: (-RISK_ORDER[f.risk], f.rule, f.id))
    return findings
