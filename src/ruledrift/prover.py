"""Exact Bit-Vector Truth-Table & Theory-Cell Semantic Prover (pure Python stdlib).

Provides a sound and complete, 100% deterministic decision procedure for
boolean combinations of:
- Boolean propositions (attributes, predicates, calls)
- 1D numeric comparisons (`<, <=, >, >=, ==, !=` against int/float literals)
- Equality comparisons (`==, !=` against string/null literals)

Key capabilities (zero external dependencies, <1ms per rule):
1. `semantic_fingerprint(tree)`:
   Computes a provably canonical semantic signature by eliminating vacuous
   boolean atoms and collapsing redundant numeric/enum partition boundaries.
   Proves Type-4 semantic equivalence across:
   - Nested ternaries / `if-elif-else` vs flat boolean expressions
   - Resolution / consensus rewrites (`vip || (!vip && paid) === vip || paid`)
   - Disjoint numeric interval splits (`(x > 0 && x <= 50) || (x > 50 && x < 100) === x > 0 && x < 100`)
   - Mutually exclusive enum branches (`role == 'admin' || (role != 'admin' && role == 'mod')`)
2. `semantic_compare(t1, t2)`:
   Computes exact semantic similarity (Jaccard over satisfying states, strict
   implication direction) and synthesizes a minimal concrete counterexample
   witness input where `t1(x) != t2(x)`.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Any

from .normalize import render_tree

MAX_BOOL_ATOMS = 8
MAX_THEORY_CELLS = 64


@dataclass(frozen=True)
class SemanticFingerprint:
    """Canonical semantic identity of a normalized condition tree."""

    bool_atoms: tuple[tuple, ...]
    num_thresholds: tuple[tuple[tuple, tuple[float, ...]], ...]
    enum_literals: tuple[tuple[tuple, tuple[tuple, ...]], ...]
    truth_vector: tuple[int, ...]  # one bitmask (over bool_atoms) per theory cell

    @property
    def essential_atoms(self) -> frozenset[tuple]:
        atoms: set[tuple] = set(self.bool_atoms)
        for lhs, _ in self.num_thresholds:
            atoms.add(lhs)
        for lhs, _ in self.enum_literals:
            atoms.add(lhs)
        return frozenset(atoms)

    def key(self) -> str:
        b_s = ",".join(render_tree(a) for a in self.bool_atoms)
        n_s = ",".join(
            f"{render_tree(lhs)}:[{','.join(_fmt_num(v) for v in vs)}]"
            for lhs, vs in self.num_thresholds
        )
        e_s = ",".join(
            f"{render_tree(lhs)}:[{','.join(render_tree(lit) for lit in lits)}]"
            for lhs, lits in self.enum_literals
        )
        t_s = ",".join(hex(m) for m in self.truth_vector)
        return f"SEM|B({b_s})|N({n_s})|E({e_s})|T({t_s})"


@dataclass(frozen=True)
class SemanticDiff:
    """Result of exact semantic comparison between two normalized condition trees."""

    equivalent: bool
    jaccard: float  # |T1 & T2| / |T1 | T2| across all states (1.0 if both empty)
    implies_1_to_2: bool  # T1 => T2
    implies_2_to_1: bool  # T2 => T1
    shared_essential_atoms: int
    total_essential_atoms: int
    counterexample: str | None  # Concrete witness where t1 != t2


def _fmt_num(val: float) -> str:
    return str(int(val)) if float(val).is_integer() else f"{val:g}"


def _is_num_lit(node: tuple) -> bool:
    return len(node) == 3 and node[0] == "lit" and node[1] in ("int", "float")


def _is_eq_lit(node: tuple) -> bool:
    return len(node) == 3 and node[0] == "lit" and node[1] in ("str", "null")


def _eval_num_cmp(op: str, x: float, rhs: float) -> bool:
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


def _collect_signature(
    node: tuple,
    bool_atoms: set[tuple],
    num_vars: dict[tuple, set[float]],
    enum_vars: dict[tuple, set[tuple]],
) -> None:
    if not node:
        return
    tag = node[0]
    if tag == "lit":
        return
    if tag == "not":
        _collect_signature(node[1], bool_atoms, num_vars, enum_vars)
        return
    if tag in ("and", "or"):
        for c in node[1:]:
            _collect_signature(c, bool_atoms, num_vars, enum_vars)
        return
    if tag == "cmp":
        op, lhs, rhs = node[1], node[2], node[3]
        if _is_num_lit(rhs):
            num_vars.setdefault(lhs, set()).add(float(rhs[2]))
            return
        if op in ("==", "!=") and _is_eq_lit(rhs):
            enum_vars.setdefault(lhs, set()).add(rhs)
            return
        # Non-literal comparison treated as atomic boolean proposition
        bool_atoms.add(node)
        return
    # Atomic boolean proposition (attr, var, call, opaque)
    bool_atoms.add(node)


def _numeric_cells(thresholds: list[float]) -> list[tuple[float, str]]:
    """Return canonical sample points (2*q + 1 cells) partitioning R at `thresholds`."""
    if not thresholds:
        return [(0.0, "0")]
    cells: list[tuple[float, str]] = []
    # (-inf, v_0)
    below = thresholds[0] - 1.0
    cells.append((below, _fmt_num(below)))
    for i, v in enumerate(thresholds):
        # {v_i}
        cells.append((v, _fmt_num(v)))
        if i + 1 < len(thresholds):
            nxt = thresholds[i + 1]
            # Prefer integer sample strictly between v and nxt if available
            int_cand = int(v) + 1
            if v < int_cand < nxt:
                mid = float(int_cand)
            else:
                mid = (v + nxt) / 2.0
            cells.append((mid, _fmt_num(mid)))
    # (v_last, +inf)
    above = thresholds[-1] + 1.0
    cells.append((above, _fmt_num(above)))
    return cells


def _enum_cells(literals: list[tuple]) -> list[tuple[tuple | None, str]]:
    """Return sample values for each literal plus a sentinel `<other>`."""
    cells: list[tuple[tuple | None, str]] = [(lit, render_tree(lit, human=True)) for lit in literals]
    cells.append((None, "<other>"))
    return cells


def _build_bool_var_masks(num_bools: int) -> tuple[int, list[int]]:
    """Build full bitmask and per-variable bitmasks over 2^num_bools assignments.

    Row index `r` (0 .. 2^k - 1) assigns bool_atoms[i] = bool((r >> i) & 1).
    """
    n_rows = 1 << num_bools
    full_mask = (1 << n_rows) - 1
    var_masks: list[int] = []
    for i in range(num_bools):
        mask = 0
        bit = 1 << i
        for r in range(n_rows):
            if r & bit:
                mask |= 1 << r
        var_masks.append(mask)
    return full_mask, var_masks


def _eval_bitmask(
    node: tuple,
    bool_index: dict[tuple, int],
    var_masks: list[int],
    full_mask: int,
    num_env: dict[tuple, float],
    enum_env: dict[tuple, tuple | None],
) -> int:
    """Evaluate `node` across ALL 2^k boolean assignments simultaneously as an int bitmask."""
    tag = node[0]
    if tag == "lit":
        return full_mask if bool(node[2]) else 0
    if tag == "not":
        return full_mask ^ _eval_bitmask(node[1], bool_index, var_masks, full_mask, num_env, enum_env)
    if tag == "and":
        acc = full_mask
        for c in node[1:]:
            acc &= _eval_bitmask(c, bool_index, var_masks, full_mask, num_env, enum_env)
            if acc == 0:
                return 0
        return acc
    if tag == "or":
        acc = 0
        for c in node[1:]:
            acc |= _eval_bitmask(c, bool_index, var_masks, full_mask, num_env, enum_env)
            if acc == full_mask:
                return full_mask
        return acc
    if tag == "cmp":
        op, lhs, rhs = node[1], node[2], node[3]
        if _is_num_lit(rhs) and lhs in num_env:
            return full_mask if _eval_num_cmp(op, num_env[lhs], float(rhs[2])) else 0
        if op in ("==", "!=") and _is_eq_lit(rhs) and lhs in enum_env:
            eq = enum_env[lhs] == rhs
            return full_mask if (eq if op == "==" else not eq) else 0
    idx = bool_index.get(node)
    if idx is not None:
        return var_masks[idx]
    return 0


def _project_bool_bitmask(mask: int, num_bools: int, keep_indices: list[int]) -> int:
    """Project a truth bitmask over `num_bools` onto a subset `keep_indices` (vacuous bits dropped)."""
    new_mask = 0
    new_n = 1 << len(keep_indices)
    for new_r in range(new_n):
        old_r = 0
        for new_i, old_i in enumerate(keep_indices):
            if (new_r >> new_i) & 1:
                old_r |= 1 << old_i
        if (mask >> old_r) & 1:
            new_mask |= 1 << new_r
    return new_mask


def _bool_var_is_vacuous(truth_vector: list[int], num_bools: int, bit_idx: int) -> bool:
    """Return True if flipping boolean variable `bit_idx` never changes the output in any cell."""
    n_rows = 1 << num_bools
    bit = 1 << bit_idx
    for mask in truth_vector:
        for r in range(n_rows):
            if not (r & bit):
                b0 = (mask >> r) & 1
                b1 = (mask >> (r | bit)) & 1
                if b0 != b1:
                    return False
    return True


def _build_domain(trees: tuple[tuple, ...]) -> tuple[
    list[tuple],
    list[tuple[tuple, list[float]]],
    list[tuple[tuple, list[tuple]]],
] | None:
    """Extract sorted boolean, numeric, and enum domains across one or more trees."""
    bool_set: set[tuple] = set()
    num_map: dict[tuple, set[float]] = {}
    enum_map: dict[tuple, set[tuple]] = {}

    for t in trees:
        _collect_signature(t, bool_set, num_map, enum_map)

    if len(bool_set) > MAX_BOOL_ATOMS:
        return None

    bool_atoms = sorted(bool_set, key=render_tree)
    num_items = [
        (lhs, sorted(num_map[lhs]))
        for lhs in sorted(num_map, key=render_tree)
    ]
    enum_items = [
        (lhs, sorted(enum_map[lhs], key=render_tree))
        for lhs in sorted(enum_map, key=render_tree)
    ]

    total_cells = 1
    for _, vs in num_items:
        total_cells *= 2 * len(vs) + 1
    for _, lits in enum_items:
        total_cells *= len(lits) + 1
    if total_cells > MAX_THEORY_CELLS:
        return None

    return bool_atoms, num_items, enum_items


def _evaluate_grid(
    tree: tuple,
    bool_atoms: list[tuple],
    num_items: list[tuple[tuple, list[float]]],
    enum_items: list[tuple[tuple, list[tuple]]],
) -> list[int]:
    """Evaluate `tree` on the full Cartesian product of numeric and enum cells."""
    bool_index = {atom: i for i, atom in enumerate(bool_atoms)}
    full_mask, var_masks = _build_bool_var_masks(len(bool_atoms))

    num_cell_lists = [_numeric_cells(vs) for _, vs in num_items]
    enum_cell_lists = [_enum_cells(lits) for _, lits in enum_items]

    grid: list[int] = []
    for num_combo in product(*num_cell_lists) if num_cell_lists else [()]:
        num_env = {num_items[i][0]: num_combo[i][0] for i in range(len(num_items))}
        for enum_combo in product(*enum_cell_lists) if enum_cell_lists else [()]:
            enum_env = {enum_items[i][0]: enum_combo[i][0] for i in range(len(enum_items))}
            grid.append(_eval_bitmask(tree, bool_index, var_masks, full_mask, num_env, enum_env))
    return grid


def semantic_fingerprint(tree: tuple) -> SemanticFingerprint | None:
    """Compute a provably canonical semantic fingerprint for `tree`.

    Returns None if the tree exceeds the exact solver budget (`MAX_BOOL_ATOMS` / `MAX_THEORY_CELLS`).
    """
    if not tree:
        return None
    domain = _build_domain((tree,))
    if domain is None:
        return None

    bool_atoms, num_items, enum_items = domain

    # Iteratively minimize: drop vacuous bools, redundant numeric splits, redundant enum literals
    changed = True
    grid = _evaluate_grid(tree, bool_atoms, num_items, enum_items)
    while changed:
        changed = False

        # 1. Eliminate vacuous boolean atoms
        if bool_atoms:
            keep_b = [
                i for i in range(len(bool_atoms))
                if not _bool_var_is_vacuous(grid, len(bool_atoms), i)
            ]
            if len(keep_b) < len(bool_atoms):
                grid = [_project_bool_bitmask(m, len(bool_atoms), keep_b) for m in grid]
                bool_atoms = [bool_atoms[i] for i in keep_b]
                changed = True

        # 2. Eliminate redundant numeric split thresholds
        if num_items:
            dims = [2 * len(vs) + 1 for _, vs in num_items] + [len(lits) + 1 for _, lits in enum_items]
            new_num_items: list[tuple[tuple, list[float]]] = []
            for dim_idx, (lhs, vs) in enumerate(num_items):
                kept_vs: list[float] = []
                for t_idx, v in enumerate(vs):
                    # Threshold v sits at coordinate 2*t_idx + 1 between 2*t_idx and 2*t_idx + 2
                    c_lo, c_pt, c_hi = 2 * t_idx, 2 * t_idx + 1, 2 * t_idx + 2
                    if not _coords_identical(grid, dims, dim_idx, (c_lo, c_pt, c_hi)):
                        kept_vs.append(v)
                    else:
                        changed = True
                if kept_vs:
                    new_num_items.append((lhs, kept_vs))
                else:
                    changed = True
            if changed:
                num_items = new_num_items
                grid = _evaluate_grid(tree, bool_atoms, num_items, enum_items)
                continue

        # 3. Eliminate redundant enum literals (those identical to `<other>`)
        if enum_items:
            dims = [2 * len(vs) + 1 for _, vs in num_items] + [len(lits) + 1 for _, lits in enum_items]
            new_enum_items: list[tuple[tuple, list[tuple]]] = []
            for e_idx, (lhs, lits) in enumerate(enum_items):
                dim_idx = len(num_items) + e_idx
                other_coord = len(lits)
                kept_lits: list[tuple] = []
                for l_idx, lit in enumerate(lits):
                    if not _coords_identical(grid, dims, dim_idx, (l_idx, other_coord)):
                        kept_lits.append(lit)
                    else:
                        changed = True
                if kept_lits:
                    new_enum_items.append((lhs, kept_lits))
                else:
                    changed = True
            if changed:
                enum_items = new_enum_items
                grid = _evaluate_grid(tree, bool_atoms, num_items, enum_items)

    return SemanticFingerprint(
        bool_atoms=tuple(bool_atoms),
        num_thresholds=tuple((lhs, tuple(vs)) for lhs, vs in num_items),
        enum_literals=tuple((lhs, tuple(lits)) for lhs, lits in enum_items),
        truth_vector=tuple(grid),
    )


def _coords_identical(
    grid: list[int],
    dims: list[int],
    axis: int,
    coords: tuple[int, ...],
) -> bool:
    """Return True if slicing `grid` along `axis` at every coordinate in `coords` is identical."""
    stride_after = 1
    for d in dims[axis + 1 :]:
        stride_after *= d
    axis_len = dims[axis]
    stride_before = axis_len * stride_after
    outer_count = len(grid) // stride_before

    c0 = coords[0]
    for outer in range(outer_count):
        base = outer * stride_before
        for inner in range(stride_after):
            ref = grid[base + c0 * stride_after + inner]
            for c in coords[1:]:
                if grid[base + c * stride_after + inner] != ref:
                    return False
    return True


def semantic_compare(t1: tuple, t2: tuple) -> SemanticDiff | None:
    """Exact semantic comparison between `t1` and `t2` with concrete counterexample witness."""
    domain = _build_domain((t1, t2))
    if domain is None:
        return None
    bool_atoms, num_items, enum_items = domain
    grid1 = _evaluate_grid(t1, bool_atoms, num_items, enum_items)
    grid2 = _evaluate_grid(t2, bool_atoms, num_items, enum_items)

    fp1 = semantic_fingerprint(t1)
    fp2 = semantic_fingerprint(t2)
    ess1 = fp1.essential_atoms if fp1 is not None else frozenset()
    ess2 = fp2.essential_atoms if fp2 is not None else frozenset()
    shared_ess = len(ess1 & ess2)
    total_ess = len(ess1 | ess2)

    inter_count = 0
    union_count = 0
    only1_count = 0
    only2_count = 0
    for m1, m2 in zip(grid1, grid2):
        inter_count += (m1 & m2).bit_count()
        union_count += (m1 | m2).bit_count()
        only1_count += (m1 & ~m2).bit_count()
        only2_count += (m2 & ~m1).bit_count()

    equivalent = (only1_count == 0 and only2_count == 0)
    jaccard = 1.0 if union_count == 0 else inter_count / union_count

    witness: str | None = None
    if not equivalent:
        witness = _synthesize_witness(t1, t2, bool_atoms, num_items, enum_items, grid1, grid2)

    return SemanticDiff(
        equivalent=equivalent,
        jaccard=jaccard,
        implies_1_to_2=(only1_count == 0),
        implies_2_to_1=(only2_count == 0),
        shared_essential_atoms=shared_ess,
        total_essential_atoms=total_ess,
        counterexample=witness,
    )


def _synthesize_witness(
    t1: tuple,
    t2: tuple,
    bool_atoms: list[tuple],
    num_items: list[tuple[tuple, list[float]]],
    enum_items: list[tuple[tuple, list[tuple]]],
    grid1: list[int],
    grid2: list[int],
) -> str | None:
    """Deterministically find a clean, minimal concrete assignment where t1 != t2."""
    num_cell_lists = [_numeric_cells(vs) for _, vs in num_items]
    enum_cell_lists = [_enum_cells(lits) for _, lits in enum_items]

    # Prefer witness cells with exact threshold/midpoint values and minimal true-bit count
    best: tuple[int, int, str] | None = None
    cell_idx = 0
    n_rows = 1 << len(bool_atoms)
    s1 = render_tree(t1, human=True)
    s2 = render_tree(t2, human=True)

    for num_combo in product(*num_cell_lists) if num_cell_lists else [()]:
        for enum_combo in product(*enum_cell_lists) if enum_cell_lists else [()]:
            diff_mask = grid1[cell_idx] ^ grid2[cell_idx]
            if diff_mask:
                # Penalty for non-integer numeric samples so clean integers are preferred
                frac_penalty = sum(
                    0 if float(num_combo[i][0]).is_integer() else 1
                    for i in range(len(num_items))
                )
                for r in range(n_rows):
                    if (diff_mask >> r) & 1:
                        hamming = r.bit_count()
                        parts: list[str] = []
                        for i in range(len(num_items)):
                            parts.append(f"{render_tree(num_items[i][0], human=True)}={num_combo[i][1]}")
                        for i in range(len(enum_items)):
                            parts.append(f"{render_tree(enum_items[i][0], human=True)}={enum_combo[i][1]}")
                        for i, atom in enumerate(bool_atoms):
                            val_s = "true" if ((r >> i) & 1) else "false"
                            parts.append(f"{render_tree(atom, human=True)}={val_s}")
                        parts.sort()
                        val1 = bool((grid1[cell_idx] >> r) & 1)
                        passes = s1 if val1 else s2
                        fails = s2 if val1 else s1
                        desc = f"{', '.join(parts)} -> satisfies '{passes}', fails '{fails}'"
                        cand_key = (frac_penalty, hamming, desc)
                        if best is None or cand_key < best:
                            best = cand_key
            cell_idx += 1

    return best[2] if best is not None else None
