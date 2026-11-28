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
from dataclasses import dataclass
from typing import Iterable, Sequence

from . import risk as risk_mod
from .hints import build_hint
from .model import RISK_ORDER, Finding, Fragment
from .normalize import count_terms, has_domain_anchor, normalize, render_tree
from .prover import SemanticFingerprint, _is_num_lit, semantic_compare, semantic_fingerprint


@dataclass(frozen=True)
class _NormItem:
    fragment: Fragment
    norm_tree: tuple
    canonical: str
    sem_key: str
    sem_fp: SemanticFingerprint | None


@dataclass(frozen=True)
class _EquivClass:
    language: str
    group_key: str
    canonical: str
    tree: tuple
    terms: frozenset[tuple]
    sem_fp: SemanticFingerprint | None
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
    if not (_is_num_lit(c1[3]) and _is_num_lit(c2[3])):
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
    c1: _EquivClass,
    c2: _EquivClass,
    *,
    min_shared_terms: int = 2,
    max_extra_terms: int = 1,
) -> tuple[str, str, str | None] | None:
    """Return `(kind, headline, witness)` if equivalence classes c1 and c2 represent drifted copies."""
    t1, t2 = c1.terms, c2.terms
    shared = t1 & t2
    only1 = t1 - t2
    only2 = t2 - t1

    # Drift A3: copies sharing 2+ terms, one has an extra term
    if len(shared) >= min_shared_terms:
        if len(only1) == 0 and 1 <= len(only2) <= max_extra_terms:
            added = ", ".join(sorted(render_tree(e, human=True) for e in only2))
            return ("extra_term", f"extra/missing term: {added}", None)
        if len(only2) == 0 and 1 <= len(only1) <= max_extra_terms:
            added = ", ".join(sorted(render_tree(e, human=True) for e in only1))
            return ("extra_term", f"extra/missing term: {added}", None)

    # Drift A4: copies of 2+ terms differing in one comparison on the same operand
    # (supports both literal bounds `amount > 0 vs >= 1` AND relational `balance >= total vs > total`)
    if len(t1) == len(t2) and len(t1) >= 2 and len(only1) == 1 and len(only2) == 1:
        e1 = next(iter(only1))
        e2 = next(iter(only2))
        if e1[0] == "cmp" and e2[0] == "cmp" and e1[2] == e2[2]:
            literal_cmp = e1[3][0] == "lit" and e2[3][0] == "lit" and (e1[1] != e2[1] or e1[3] != e2[3])
            relational_cmp = e1[3] == e2[3] and e1[1] != e2[1]
            if literal_cmp or relational_cmp:
                s1, s2 = sorted((render_tree(e1, human=True), render_tree(e2, human=True)))
                ordered_e1, ordered_e2 = (
                    (e1, e2) if render_tree(e1, human=True) <= render_tree(e2, human=True) else (e2, e1)
                )
                witness = _numeric_counterexample(ordered_e1, ordered_e2)
                if witness is None:
                    sem = semantic_compare(ordered_e1, ordered_e2)
                    if sem is not None and sem.compact_witness is not None:
                        witness = sem.compact_witness
                return ("comparison", f"comparison differs: {s1} vs {s2}", witness)

    # Semantic Prover Drift: catches subtle branch/ternary/membership drift:
    # - >= 3 shared essential atoms with Jaccard >= 0.50 (e.g. VIP !hold bypass bug), OR
    # - >= 2 shared essential atoms with strict semantic implication & Jaccard >= 0.50
    #   when enum/numeric membership tightened/loosened (e.g. region in ['SK','CZ','DE'] vs ['SK','CZ']).
    # (Case 5 `ready && !hold` vs `ready && hold` has Jaccard = 0.0 -> never matched.)
    if c1.sem_fp is not None and c2.sem_fp is not None:
        ess1 = c1.sem_fp.essential_atoms
        ess2 = c2.sem_fp.essential_atoms
        shared_ess = len(ess1 & ess2)
        sym_diff_ess = len(ess1 ^ ess2)
        has_theory = bool(
            c1.sem_fp.enum_literals
            or c2.sem_fp.enum_literals
            or c1.sem_fp.num_thresholds
            or c2.sem_fp.num_thresholds
            or c1.sem_fp.rel_pairs
            or c2.sem_fp.rel_pairs
        )
        if (shared_ess >= 3 and sym_diff_ess <= 1) or (shared_ess >= 2 and sym_diff_ess == 0 and has_theory):
            diff = semantic_compare(c1.tree, c2.tree)
            if diff is not None and not diff.equivalent and diff.jaccard >= 0.50:
                headline = (
                    f"diverges when: {diff.diff_formula}"
                    if diff.diff_formula is not None
                    else f"semantic logic drift (overlap {diff.jaccard:.0%})"
                )
                return ("semantic", headline, diff.compact_witness)

    return None


def _stable_finding_id(group_keys: Iterable[str]) -> str:
    """Stable hash of the sorted set of canonical normalized forms in the group."""
    payload = "\n".join(sorted(set(group_keys))).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def detect(
    fragments: Sequence[Fragment],
    min_terms: int = 2,
    *,
    ignored_ids: set[str] | frozenset[str] = frozenset(),
) -> list[Finding]:
    """Group duplicates (RD001) and find drift (RD002). Stage 1 (A2), stage 2 (A3, A4), stage 3 (A5, A6)."""
    # 1. Normalize and filter by min_terms (applied last per Plan L141) and domain anchor (A7)
    eligible: list[_NormItem] = []
    for frag in fragments:
        norm_tree = normalize(frag)
        if not norm_tree or count_terms(norm_tree) < min_terms:
            continue
        if not has_domain_anchor(norm_tree):
            continue
        canonical = render_tree(norm_tree)
        sem_fp = semantic_fingerprint(norm_tree)
        # Skip vacuous tautologies/contradictions (0 essential atoms)
        if sem_fp is not None and len(sem_fp.essential_atoms) == 0:
            continue
        sem_key = sem_fp.key() if sem_fp is not None else canonical
        eligible.append(
            _NormItem(
                fragment=frag,
                norm_tree=norm_tree,
                canonical=canonical,
                sem_key=sem_key,
                sem_fp=sem_fp,
            )
        )

    if not eligible:
        return []

    # 2. Group semantically identical expressions per language (Plan L31: no cross-language matching)
    by_key: dict[tuple[str, str], list[_NormItem]] = {}
    for item in eligible:
        by_key.setdefault((item.fragment.language, item.sem_key), []).append(item)

    classes: list[_EquivClass] = []
    for lang, gkey in sorted(by_key):
        members = tuple(sorted(by_key[(lang, gkey)], key=lambda m: _frag_sort_key(m.fragment)))
        # Pick the shortest canonical tree as clean representative (e.g. flat over expanded)
        rep = min(members, key=lambda m: (len(m.canonical), m.canonical))
        classes.append(
            _EquivClass(
                language=lang,
                group_key=gkey,
                canonical=rep.canonical,
                tree=rep.norm_tree,
                terms=_conjunctive_terms(rep.norm_tree),
                sem_fp=rep.sem_fp,
                members=members,
            )
        )

    # 3. Connect drifted equivalence classes within the same language
    uf = _UnionFind(len(classes))
    edge_diffs: dict[tuple[int, int], tuple[str, str | None]] = {}
    edge_pairs: dict[tuple[int, int], tuple[tuple, tuple]] = {}
    for i in range(len(classes)):
        for j in range(i + 1, len(classes)):
            if classes[i].language != classes[j].language:
                continue
            drift = _pair_drift(classes[i], classes[j])
            if drift is not None:
                uf.union(i, j)
                edge_diffs[(i, j)] = (drift[1], drift[2])
                edge_pairs[(i, j)] = (classes[i].tree, classes[j].tree)

    components: dict[int, list[int]] = {}
    for idx in range(len(classes)):
        components.setdefault(uf.find(idx), []).append(idx)

    # 4. Build Findings
    findings: list[Finding] = []
    for comp_indices in components.values():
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

        is_drift = len(comp_indices) > 1

        differences: list[str] = []
        if is_drift:
            comp_set = set(comp_indices)
            term_counts: dict[tuple, int] = {}
            total_copies = len(comp_items)
            for item in comp_items:
                for term in _conjunctive_terms(item.norm_tree):
                    term_counts[term] = term_counts.get(term, 0) + 1

            headlines: set[str] = set()
            witnesses: set[str] = set()
            for (i, j), (headline, witness) in sorted(edge_diffs.items()):
                if not (i in comp_set and j in comp_set):
                    continue
                if headline.startswith("extra/missing term: "):
                    label = headline.removeprefix("extra/missing term: ")
                    matched_term = None
                    matched_cnt = None
                    for term, cnt in term_counts.items():
                        if render_tree(term, human=True) == label:
                            matched_term = term
                            matched_cnt = cnt
                            break
                    if matched_term is not None and matched_cnt is not None and matched_cnt < total_copies:
                        absent_locs = [
                            f"{m.fragment.loc.file}:{m.fragment.loc.start_line}"
                            for m in comp_items
                            if matched_term not in _conjunctive_terms(m.norm_tree)
                        ]
                        absent_s = ", ".join(absent_locs[:3])
                        if len(absent_locs) > 3:
                            absent_s += f" +{len(absent_locs) - 3} more"
                        headlines.add(
                            f"missing term: {label} (absent in {absent_s}; present in {matched_cnt} of {total_copies} copies)"
                        )
                    else:
                        headlines.add(headline)
                    t_a, t_b = edge_pairs[(i, j)]
                    sem = semantic_compare(t_a, t_b)
                    if sem is not None and sem.compact_witness is not None:
                        witnesses.add(f"witness: {sem.compact_witness}")
                else:
                    headlines.add(headline)
                    if witness is not None:
                        witnesses.add(f"witness: {witness}")

            # Put crisp human-readable headlines first, compact witness entries after (for JSON/HTML/agents)
            differences = sorted(headlines) + sorted(witnesses)

        rule = "RD002" if is_drift else "RD001"
        finding_risk = risk_mod.for_rule(rule)
        finding_id = _stable_finding_id(group_keys)
        ignored = finding_id in ignored_ids
        diff_tuple = tuple(differences)
        hint = build_hint(
            rule=rule,
            fragments=frags,
            difference=diff_tuple,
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
            )
        )

    findings.sort(key=lambda f: (-RISK_ORDER[f.risk], f.rule, f.id))
    return findings
