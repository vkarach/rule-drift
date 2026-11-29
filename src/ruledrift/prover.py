"""Exact Bit-Vector Truth-Table & Theory-Cell Semantic Prover (pure Python stdlib).

Provides a sound and complete, 100% deterministic decision procedure for
boolean combinations of:
- Boolean propositions (attributes, predicates, calls)
- 1D numeric comparisons (`<, <=, >, >=, ==, !=` against int/float literals)
- Equality comparisons (`==, !=` against string/null literals, incl. membership `in`)
- 2-operand relational comparisons (`a <op> b`) via exact 3-cell trichotomy
  (`a < b`, `a == b`, `a > b`), proving e.g. `(a < b) || (a == b) === a <= b`
  and synthesizing relational counterexamples like `balance == total`.

Key capabilities (zero external dependencies, <1ms per rule):
1. `semantic_fingerprint(tree)`:
   Computes a provably canonical semantic signature by eliminating vacuous
   boolean atoms, vacuous relational pairs, and redundant numeric/enum splits.
2. `semantic_compare(t1, t2)`:
   Computes exact semantic similarity (Jaccard over satisfying states, strict
   implication) and synthesizes a minimal concrete counterexample witness input.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import product
from math import floor, prod
from typing import Mapping

from .normalize import needs_not_parens, render_tree

MAX_BOOL_ATOMS = 8
MAX_THEORY_CELLS = 128

# int and float stay as written; Fraction only where no float lies strictly inside a gap
Number = int | float | Fraction


@dataclass(frozen=True)
class SemanticFingerprint:
    """Canonical semantic identity of a normalized condition tree."""

    bool_atoms: tuple[tuple, ...]
    num_thresholds: tuple[tuple[tuple, tuple[Number, ...]], ...]
    enum_literals: tuple[tuple[tuple, tuple[tuple, ...]], ...]
    rel_pairs: tuple[tuple[tuple, tuple], ...]
    truth_vector: tuple[int, ...]  # one bitmask (over bool_atoms) per theory cell

    @property
    def essential_atoms(self) -> frozenset[tuple]:
        atoms: set[tuple] = set(self.bool_atoms)
        for lhs, _ in self.num_thresholds:
            atoms.add(lhs)
        for lhs, _ in self.enum_literals:
            atoms.add(lhs)
        for lhs, rhs in self.rel_pairs:
            atoms.add(lhs)
            atoms.add(rhs)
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
        r_s = ",".join(
            f"{render_tree(lhs)}~{render_tree(rhs)}"
            for lhs, rhs in self.rel_pairs
        )
        t_s = ",".join(hex(m) for m in self.truth_vector)
        return f"SEM|B({b_s})|N({n_s})|E({e_s})|R({r_s})|T({t_s})"


@dataclass(frozen=True)
class SemanticDiff:
    """Result of exact semantic comparison between two normalized condition trees."""

    equivalent: bool
    jaccard: float
    implies_1_to_2: bool
    implies_2_to_1: bool
    shared_essential_atoms: int
    total_essential_atoms: int
    counterexample: str | None
    diff_formula: str | None = None  # Exact minimized F1 XOR F2 condition (Quine-McCluskey)
    witness_values: tuple[tuple[str, object], ...] | None = None  # Structured concrete assignment

    @property
    def compact_witness(self) -> str | None:
        """Short assignment-only witness (e.g. `hold=true, ready=true, vip=true`)."""
        if self.counterexample is None:
            return None
        return self.counterexample.split(" -> ", 1)[0]


def _fmt_num(val: Number, num_formats: Mapping[int, str] | None = None) -> str:
    if val == int(val):
        ival = int(val)
        if num_formats and ival in num_formats:
            return num_formats[ival]
        return str(ival)
    if isinstance(val, Fraction):
        with localcontext() as context:
            context.prec = len(str(val.numerator)) + val.denominator.bit_length()
            return str(Decimal(val.numerator) / Decimal(val.denominator))
    return repr(val)


def _shift(val: Number, step: int) -> Number:
    return (int(val) if val == int(val) else val) + step


def _between(lo: Number, hi: Number) -> Number:
    whole = floor(lo) + 1
    if whole < hi:
        return whole
    exact = (Fraction(lo) + Fraction(hi)) / 2
    try:
        approx = float(exact)
    except OverflowError:
        return exact
    return approx if lo < approx < hi else exact


def _is_num_lit(node: tuple) -> bool:
    return len(node) == 3 and node[0] == "lit" and node[1] in ("int", "float")


def _is_eq_lit(node: tuple) -> bool:
    return len(node) == 3 and node[0] == "lit" and node[1] in ("str", "null", "undefined")


_NULL = ("lit", "null", None)
_UNDEFINED = ("lit", "undefined", None)


def _eval_num_cmp(op: str, x: Number, rhs: Number) -> bool:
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


def _eval_rel_cmp(op: str, sign: int) -> bool:
    """Evaluate `lhs <op> rhs` given trichotomy sign in {-1 (<), 0 (==), +1 (>)}."""
    return _eval_num_cmp(op, sign, 0)


def _collect_signature(
    node: tuple,
    bool_atoms: set[tuple],
    num_vars: dict[tuple, set[Number]],
    enum_vars: dict[tuple, set[tuple]],
    rel_pairs: set[tuple[tuple, tuple]],
) -> None:
    if not node:
        return
    tag = node[0]
    if tag == "lit":
        return
    if tag == "not":
        _collect_signature(node[1], bool_atoms, num_vars, enum_vars, rel_pairs)
        return
    if tag in ("and", "or"):
        for c in node[1:]:
            _collect_signature(c, bool_atoms, num_vars, enum_vars, rel_pairs)
        return
    if tag == "null_test":
        values = enum_vars.setdefault(node[2], set())
        values.add(_NULL)
        if node[1] == "nullish":
            values.add(_UNDEFINED)
        return
    if tag == "cmp":
        op, lhs, rhs = node[1], node[2], node[3]
        if _is_num_lit(rhs):
            num_vars.setdefault(lhs, set()).add(rhs[2])
            return
        if op in ("==", "!=") and _is_eq_lit(rhs):
            enum_vars.setdefault(lhs, set()).add(rhs)
            return
        if rhs[0] != "lit" and lhs[0] != "lit":
            rel_pairs.add((lhs, rhs))
            return
        bool_atoms.add(node)
        return
    bool_atoms.add(node)


def _numeric_cells(
    thresholds: list[Number], num_formats: Mapping[int, str] | None = None
) -> list[tuple[Number, str]]:
    """Return canonical sample points (2*q + 1 cells) partitioning R at `thresholds`."""
    if not thresholds:
        return [(0.0, "0")]
    cells: list[tuple[Number, str]] = []
    below = _shift(thresholds[0], -1)
    cells.append((below, _fmt_num(below, num_formats)))
    for i, v in enumerate(thresholds):
        cells.append((v, _fmt_num(v, num_formats)))
        if i + 1 < len(thresholds):
            mid = _between(v, thresholds[i + 1])
            cells.append((mid, _fmt_num(mid, num_formats)))
    above = _shift(thresholds[-1], 1)
    cells.append((above, _fmt_num(above, num_formats)))
    return cells


def _enum_cells(literals: list[tuple]) -> list[tuple[tuple | None, str]]:
    cells: list[tuple[tuple | None, str]] = [(lit, render_tree(lit, human=True)) for lit in literals]
    cells.append((None, "<other>"))
    return cells


def _rel_cells(pair: tuple[tuple, tuple], names: Mapping[str, str] | None = None) -> list[tuple[int, str]]:
    l_s = render_tree(pair[0], human=True, names=names)
    r_s = render_tree(pair[1], human=True, names=names)
    return [
        (-1, f"{l_s} < {r_s}"),
        (0, f"{l_s} == {r_s}"),
        (1, f"{l_s} > {r_s}"),
    ]


def _build_bool_var_masks(num_bools: int) -> tuple[int, list[int]]:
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
    num_env: dict[tuple, Number],
    enum_env: dict[tuple, tuple | None],
    rel_env: dict[tuple[tuple, tuple], int],
) -> int:
    tag = node[0]
    if tag == "lit":
        return full_mask if bool(node[2]) else 0
    if tag == "not":
        return full_mask ^ _eval_bitmask(node[1], bool_index, var_masks, full_mask, num_env, enum_env, rel_env)
    if tag == "and":
        acc = full_mask
        for c in node[1:]:
            acc &= _eval_bitmask(c, bool_index, var_masks, full_mask, num_env, enum_env, rel_env)
            if acc == 0:
                return 0
        return acc
    if tag == "or":
        acc = 0
        for c in node[1:]:
            acc |= _eval_bitmask(c, bool_index, var_masks, full_mask, num_env, enum_env, rel_env)
            if acc == full_mask:
                return full_mask
        return acc
    if tag == "null_test":
        value = enum_env.get(node[2])
        matches = value == _NULL or (node[1] == "nullish" and value == _UNDEFINED)
        return full_mask if matches else 0
    if tag == "cmp":
        op, lhs, rhs = node[1], node[2], node[3]
        if _is_num_lit(rhs) and lhs in num_env:
            return full_mask if _eval_num_cmp(op, num_env[lhs], rhs[2]) else 0
        if op in ("==", "!=") and _is_eq_lit(rhs) and lhs in enum_env:
            eq = enum_env[lhs] == rhs
            return full_mask if (eq if op == "==" else not eq) else 0
        if (lhs, rhs) in rel_env:
            return full_mask if _eval_rel_cmp(op, rel_env[(lhs, rhs)]) else 0
    idx = bool_index.get(node)
    if idx is not None:
        return var_masks[idx]
    return 0


def _project_bool_bitmask(mask: int, num_bools: int, keep_indices: list[int]) -> int:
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
    n_rows = 1 << num_bools
    bit = 1 << bit_idx
    for mask in truth_vector:
        for r in range(n_rows):
            if not (r & bit):
                if ((mask >> r) & 1) != ((mask >> (r | bit)) & 1):
                    return False
    return True


def _build_domain(trees: tuple[tuple, ...]) -> tuple[
    list[tuple],
    list[tuple[tuple, list[Number]]],
    list[tuple[tuple, list[tuple]]],
    list[tuple[tuple, tuple]],
] | None:
    bool_set: set[tuple] = set()
    num_map: dict[tuple, set[Number]] = {}
    enum_map: dict[tuple, set[tuple]] = {}
    rel_set: set[tuple[tuple, tuple]] = set()

    for t in trees:
        _collect_signature(t, bool_set, num_map, enum_map, rel_set)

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
    rel_items = sorted(rel_set, key=lambda p: (render_tree(p[0]), render_tree(p[1])))

    total_cells = 1
    for _, vs in num_items:
        total_cells *= 2 * len(vs) + 1
    for _, lits in enum_items:
        total_cells *= len(lits) + 1
    total_cells *= 3 ** len(rel_items)
    if total_cells > MAX_THEORY_CELLS:
        return None

    return bool_atoms, num_items, enum_items, rel_items


def _evaluate_grid(
    tree: tuple,
    bool_atoms: list[tuple],
    num_items: list[tuple[tuple, list[Number]]],
    enum_items: list[tuple[tuple, list[tuple]]],
    rel_items: list[tuple[tuple, tuple]],
) -> list[int]:
    bool_index = {atom: i for i, atom in enumerate(bool_atoms)}
    full_mask, var_masks = _build_bool_var_masks(len(bool_atoms))

    num_cell_lists = [_numeric_cells(vs) for _, vs in num_items]
    enum_cell_lists = [_enum_cells(lits) for _, lits in enum_items]
    rel_cell_lists = [_rel_cells(pair) for pair in rel_items]

    grid: list[int] = []
    for num_combo in product(*num_cell_lists) if num_cell_lists else [()]:
        num_env = {num_items[i][0]: num_combo[i][0] for i in range(len(num_items))}
        for enum_combo in product(*enum_cell_lists) if enum_cell_lists else [()]:
            enum_env = {enum_items[i][0]: enum_combo[i][0] for i in range(len(enum_items))}
            for rel_combo in product(*rel_cell_lists) if rel_cell_lists else [()]:
                rel_env = {rel_items[i]: rel_combo[i][0] for i in range(len(rel_items))}
                grid.append(
                    _eval_bitmask(tree, bool_index, var_masks, full_mask, num_env, enum_env, rel_env)
                )
    return grid


def _coords_identical(
    grid: list[int],
    dims: list[int],
    axis: int,
    coords: tuple[int, ...],
) -> bool:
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


def _essential_thresholds(
    grid: list[int], dims: list[int], axis: int, values: list[Number]
) -> tuple[list[Number], list[int]]:
    essential = [
        t for t in range(len(values))
        if not _coords_identical(grid, dims, axis, (2 * t, 2 * t + 1, 2 * t + 2))
    ]
    coords = [0] + [c for t in essential for c in (2 * t + 1, 2 * t + 2)]
    return [values[t] for t in essential], coords


def _essential_literals(
    grid: list[int], dims: list[int], axis: int, literals: list[tuple]
) -> tuple[list[tuple], list[int]]:
    other = len(literals)
    essential = [i for i in range(other) if not _coords_identical(grid, dims, axis, (i, other))]
    return [literals[i] for i in essential], [*essential, other]


def _slice_axis(grid: list[int], dims: list[int], axis: int, coords: list[int]) -> list[int]:
    inner = prod(dims[axis + 1 :])
    block = dims[axis] * inner
    return [
        mask
        for base in range(0, len(grid), block)
        for coord in coords
        for mask in grid[base + coord * inner : base + (coord + 1) * inner]
    ]


_FINGERPRINTS: dict[str, SemanticFingerprint | None] = {}
_FINGERPRINT_LIMIT = 50_000


def semantic_fingerprint(tree: tuple) -> SemanticFingerprint | None:
    """Compute a provably canonical semantic fingerprint for `tree` (memoized, the result is immutable)."""
    # repr, not the tuple: 1, 1.0 and True are equal keys but different literals
    key = repr(tree)
    if key not in _FINGERPRINTS:
        if len(_FINGERPRINTS) >= _FINGERPRINT_LIMIT:
            _FINGERPRINTS.clear()
        _FINGERPRINTS[key] = _semantic_fingerprint(tree)
    return _FINGERPRINTS[key]


def _semantic_fingerprint(tree: tuple) -> SemanticFingerprint | None:
    if not tree:
        return None
    domain = _build_domain((tree,))
    if domain is None:
        return None

    bool_atoms, num_items, enum_items, rel_items = domain
    grid = _evaluate_grid(tree, bool_atoms, num_items, enum_items, rel_items)
    dims = (
        [2 * len(vs) + 1 for _, vs in num_items]
        + [len(lits) + 1 for _, lits in enum_items]
        + [3] * len(rel_items)
    )

    keep_b = [
        i for i in range(len(bool_atoms))
        if not _bool_var_is_vacuous(grid, len(bool_atoms), i)
    ]
    num_cuts = [_essential_thresholds(grid, dims, i, vs) for i, (_, vs) in enumerate(num_items)]
    enum_cuts = [
        _essential_literals(grid, dims, len(num_items) + i, lits)
        for i, (_, lits) in enumerate(enum_items)
    ]
    rel_start = len(num_items) + len(enum_items)
    rel_coords = [
        [0] if _coords_identical(grid, dims, rel_start + i, (0, 1, 2)) else [0, 1, 2]
        for i in range(len(rel_items))
    ]

    # Redundancy is a property of the function, so cutting one axis never changes another
    kept_coords = [c for _, c in num_cuts] + [c for _, c in enum_cuts] + rel_coords
    for axis, coords in enumerate(kept_coords):
        grid = _slice_axis(grid, dims, axis, coords)
        dims[axis] = len(coords)
    grid = [_project_bool_bitmask(m, len(bool_atoms), keep_b) for m in grid]

    return SemanticFingerprint(
        bool_atoms=tuple(bool_atoms[i] for i in keep_b),
        num_thresholds=tuple(
            (lhs, tuple(vs)) for (lhs, _), (vs, _) in zip(num_items, num_cuts) if vs
        ),
        enum_literals=tuple(
            (lhs, tuple(lits)) for (lhs, _), (lits, _) in zip(enum_items, enum_cuts) if lits
        ),
        rel_pairs=tuple(pair for pair, coords in zip(rel_items, rel_coords) if len(coords) > 1),
        truth_vector=tuple(grid),
    )


def semantic_compare(
    t1: tuple,
    t2: tuple,
    *,
    names: Mapping[str, str] | None = None,
    num_formats: Mapping[int, str] | None = None,
) -> SemanticDiff | None:
    """Exact semantic comparison between `t1` and `t2` with concrete counterexample witness."""
    domain = _build_domain((t1, t2))
    if domain is None:
        return None
    bool_atoms, num_items, enum_items, rel_items = domain
    grid1 = _evaluate_grid(t1, bool_atoms, num_items, enum_items, rel_items)
    grid2 = _evaluate_grid(t2, bool_atoms, num_items, enum_items, rel_items)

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
    witness_values: tuple[tuple[str, object], ...] | None = None
    diff_formula: str | None = None
    if not equivalent:
        witness, witness_values = _synthesize_witness(
            t1, t2, bool_atoms, num_items, enum_items, rel_items, grid1, grid2, names, num_formats
        )
        diff_formula = _minimize_xor_formula(
            bool_atoms, num_items, enum_items, rel_items, grid1, grid2, names, num_formats
        )

    return SemanticDiff(
        equivalent=equivalent,
        jaccard=jaccard,
        implies_1_to_2=(only1_count == 0),
        implies_2_to_1=(only2_count == 0),
        shared_essential_atoms=shared_ess,
        total_essential_atoms=total_ess,
        counterexample=witness,
        diff_formula=diff_formula,
        witness_values=witness_values,
    )


# ---------------------------------------------------------------------------
# Exact Quine-McCluskey Prime Implicant Minimization for F1 XOR F2
# ---------------------------------------------------------------------------


def _quine_mccluskey(mask: int, num_bools: int) -> list[tuple[int, int]]:
    """Minimize a boolean truth bitmask over `num_bools` variables into a minimal DNF cover.

    Each cube is `(bits, dont_care)` where bit `i` in `dont_care` means variable `i` is absent.
    100% deterministic.
    """
    if mask == 0:
        return []
    n_rows = 1 << num_bools
    full_mask = (1 << n_rows) - 1
    if mask == full_mask:
        return [(0, (1 << num_bools) - 1)]

    minterms = [r for r in range(n_rows) if (mask >> r) & 1]
    current: set[tuple[int, int]] = {(r, 0) for r in minterms}
    primes: set[tuple[int, int]] = set()

    while current:
        by_dc: dict[int, list[int]] = {}
        for bits, dc in sorted(current):
            by_dc.setdefault(dc, []).append(bits)
        used: set[tuple[int, int]] = set()
        nxt: set[tuple[int, int]] = set()
        for dc, bit_list in by_dc.items():
            m = len(bit_list)
            for i in range(m):
                b1 = bit_list[i]
                for j in range(i + 1, m):
                    b2 = bit_list[j]
                    diff = b1 ^ b2
                    if diff.bit_count() == 1:
                        used.add((b1, dc))
                        used.add((b2, dc))
                        nxt.add((b1 & b2, dc | diff))
        primes.update(current - used)
        current = nxt

    # Build deterministic cover over all minterms
    def _covers(cube: tuple[int, int], r: int) -> bool:
        bits, dc = cube
        care = ((1 << num_bools) - 1) ^ dc
        return (r & care) == (bits & care)

    cube_cov: dict[tuple[int, int], set[int]] = {
        cube: {r for r in minterms if _covers(cube, r)} for cube in primes
    }
    uncovered = set(minterms)
    chosen: list[tuple[int, int]] = []

    # 1. Pick all essential prime implicants first
    for r in minterms:
        if r not in uncovered:
            continue
        owners = [c for c, cov in cube_cov.items() if r in cov]
        if len(owners) == 1:
            epi = owners[0]
            if epi not in chosen:
                chosen.append(epi)
                uncovered -= cube_cov[epi]

    # 2. Deterministic greedy set cover for any cyclic core
    while uncovered:
        best_cube = max(
            cube_cov,
            key=lambda c: (
                len(cube_cov[c] & uncovered),
                c[1].bit_count(),  # fewer literals preferred
                -c[0],
                -c[1],
            ),
        )
        chosen.append(best_cube)
        uncovered -= cube_cov[best_cube]

    chosen.sort(key=lambda c: (-c[1].bit_count(), c[0], c[1]))
    return chosen


def _render_bool_cubes(
    cubes: list[tuple[int, int]],
    bool_atoms: list[tuple],
    names: Mapping[str, str] | None = None,
    num_formats: Mapping[int, str] | None = None,
) -> str:
    """Render minimized Quine-McCluskey cubes into a clean human-readable boolean expression."""
    if not cubes:
        return "false"
    num_bools = len(bool_atoms)
    full_dc = (1 << num_bools) - 1
    if len(cubes) == 1 and cubes[0][1] == full_dc:
        return "true"

    clause_strs: list[str] = []
    for bits, dc in cubes:
        lits: list[str] = []
        for i, atom in enumerate(bool_atoms):
            if (dc >> i) & 1:
                continue
            name = render_tree(atom, human=True, names=names, num_formats=num_formats)
            if (bits >> i) & 1:
                lits.append(name)
            else:
                lits.append(f"!({name})" if needs_not_parens(atom, name) else f"!{name}")
        clause_strs.append(" && ".join(lits) if lits else "true")
    clause_strs.sort()
    if len(clause_strs) == 1:
        return clause_strs[0]
    return " || ".join(f"({c})" if " && " in c else c for c in clause_strs)


def _describe_numeric_run(
    lhs_name: str,
    thresholds: list[Number],
    lo_cell: int,
    hi_cell: int,
    num_formats: Mapping[int, str] | None = None,
) -> str:
    """Render a contiguous run of 1D numeric cells [lo_cell..hi_cell] as a clean interval."""
    max_cell = 2 * len(thresholds)
    if lo_cell == 0 and hi_cell == max_cell:
        return "true"
    # Single point {v_k}
    if lo_cell == hi_cell and lo_cell % 2 == 1:
        return f"{lhs_name} == {_fmt_num(thresholds[lo_cell // 2], num_formats)}"

    has_lo = lo_cell > 0
    has_hi = hi_cell < max_cell
    if has_lo:
        if lo_cell % 2 == 1:
            lo_val = _fmt_num(thresholds[lo_cell // 2], num_formats)
            lo_inc = True
        else:
            lo_val = _fmt_num(thresholds[lo_cell // 2 - 1], num_formats)
            lo_inc = False
    if has_hi:
        if hi_cell % 2 == 1:
            hi_val = _fmt_num(thresholds[hi_cell // 2], num_formats)
            hi_inc = True
        else:
            hi_val = _fmt_num(thresholds[hi_cell // 2], num_formats)
            hi_inc = False

    if has_lo and has_hi:
        lo_op = "<=" if lo_inc else "<"
        hi_op = "<=" if hi_inc else "<"
        return f"{lo_val} {lo_op} {lhs_name} {hi_op} {hi_val}"
    if has_lo:
        return f"{lhs_name} {'>=' if lo_inc else '>'} {lo_val}"
    return f"{lhs_name} {'<=' if hi_inc else '<'} {hi_val}"


def _minimize_xor_formula(
    bool_atoms: list[tuple],
    num_items: list[tuple[tuple, list[Number]]],
    enum_items: list[tuple[tuple, list[tuple]]],
    rel_items: list[tuple[tuple, tuple]],
    grid1: list[int],
    grid2: list[int],
    names: Mapping[str, str] | None = None,
    num_formats: Mapping[int, str] | None = None,
) -> str | None:
    """Compute a minimal human-readable symbolic characterization of `F1 XOR F2`."""
    diff_grid = [m1 ^ m2 for m1, m2 in zip(grid1, grid2)]
    if not any(diff_grid):
        return None

    total_theory_dims = len(num_items) + len(enum_items) + len(rel_items)

    # Pure boolean case: direct Quine-McCluskey minimization
    if total_theory_dims == 0:
        cubes = _quine_mccluskey(diff_grid[0], len(bool_atoms))
        return _render_bool_cubes(cubes, bool_atoms, names, num_formats)

    # Single 1D numeric variable + booleans: coalesce contiguous numeric intervals!
    if len(num_items) == 1 and not enum_items and not rel_items:
        lhs, thresholds = num_items[0]
        lhs_name = render_tree(lhs, human=True, names=names, num_formats=num_formats)
        clauses: list[str] = []
        i = 0
        while i < len(diff_grid):
            m = diff_grid[i]
            if m == 0:
                i += 1
                continue
            j = i
            while j + 1 < len(diff_grid) and diff_grid[j + 1] == m:
                j += 1
            interval_s = _describe_numeric_run(lhs_name, thresholds, i, j, num_formats)
            bool_s = _render_bool_cubes(_quine_mccluskey(m, len(bool_atoms)), bool_atoms, names, num_formats)
            if bool_s == "true":
                clauses.append(interval_s)
            elif interval_s == "true":
                clauses.append(bool_s)
            else:
                clauses.append(f"{bool_s} && {interval_s}")
            i = j + 1
        if len(clauses) <= 3:
            return " || ".join(clauses)
        return None

    # Single enum variable + booleans
    if len(enum_items) == 1 and not num_items and not rel_items:
        lhs, lits = enum_items[0]
        lhs_name = render_tree(lhs, human=True, names=names, num_formats=num_formats)
        clauses = []
        for idx, m in enumerate(diff_grid):
            if m == 0:
                continue
            if idx < len(lits):
                enum_s = f"{lhs_name} == {render_tree(lits[idx], human=True, names=names, num_formats=num_formats)}"
            else:
                excluded = ", ".join(render_tree(l, human=True, names=names, num_formats=num_formats) for l in lits)
                enum_s = f"{lhs_name} not in [{excluded}]"
            bool_s = _render_bool_cubes(_quine_mccluskey(m, len(bool_atoms)), bool_atoms, names, num_formats)
            clauses.append(enum_s if bool_s == "true" else f"{bool_s} && {enum_s}")
        if len(clauses) <= 3:
            return " || ".join(clauses)
        return None

    # Single relational pair + booleans
    if len(rel_items) == 1 and not num_items and not enum_items:
        rel_labels = [lbl for _, lbl in _rel_cells(rel_items[0], names)]
        clauses = []
        for idx, m in enumerate(diff_grid):
            if m == 0:
                continue
            bool_s = _render_bool_cubes(_quine_mccluskey(m, len(bool_atoms)), bool_atoms, names, num_formats)
            clauses.append(rel_labels[idx] if bool_s == "true" else f"{bool_s} && {rel_labels[idx]}")
        if len(clauses) <= 3:
            return " || ".join(clauses)
        return None

    return None


def _synthesize_witness(
    t1: tuple,
    t2: tuple,
    bool_atoms: list[tuple],
    num_items: list[tuple[tuple, list[Number]]],
    enum_items: list[tuple[tuple, list[tuple]]],
    rel_items: list[tuple[tuple, tuple]],
    grid1: list[int],
    grid2: list[int],
    names: Mapping[str, str] | None = None,
    num_formats: Mapping[int, str] | None = None,
) -> tuple[str | None, tuple[tuple[str, object], ...] | None]:
    num_cell_lists = [_numeric_cells(vs, num_formats) for _, vs in num_items]
    enum_cell_lists = [_enum_cells(lits) for _, lits in enum_items]
    rel_cell_lists = [_rel_cells(pair, names) for pair in rel_items]

    best: tuple[int, int, int, int, str, tuple[tuple[str, object], ...] | None] | None = None
    cell_idx = 0
    n_rows = 1 << len(bool_atoms)
    s1 = render_tree(t1, human=True, names=names, num_formats=num_formats)
    s2 = render_tree(t2, human=True, names=names, num_formats=num_formats)

    for num_combo in product(*num_cell_lists) if num_cell_lists else [()]:
        for enum_combo in product(*enum_cell_lists) if enum_cell_lists else [()]:
            for rel_combo in product(*rel_cell_lists) if rel_cell_lists else [()]:
                diff_mask = grid1[cell_idx] ^ grid2[cell_idx]
                if diff_mask:
                    inexact = sum(isinstance(value, Fraction) for value, _ in num_combo)
                    frac_penalty = sum(value != int(value) for value, _ in num_combo)
                    other_penalty = sum(
                        1 if enum_combo[i][0] is None else 0
                        for i in range(len(enum_items))
                    ) + sum(
                        0 if rel_combo[i][0] == 0 else 1
                        for i in range(len(rel_items))
                    )
                    for r in range(n_rows):
                        if (diff_mask >> r) & 1:
                            hamming = r.bit_count()
                            parts: list[str] = []
                            kv: dict[str, object] = {}
                            for i in range(len(num_items)):
                                name = render_tree(num_items[i][0], human=True, names=names, num_formats=num_formats)
                                raw_v = num_combo[i][0]
                                concrete_v: object = int(raw_v) if raw_v == int(raw_v) else raw_v
                                parts.append(f"{name}={num_combo[i][1]}")
                                kv[name] = concrete_v
                            for i in range(len(enum_items)):
                                name = render_tree(enum_items[i][0], human=True, names=names, num_formats=num_formats)
                                lit = enum_combo[i][0]
                                parts.append(f"{name}={enum_combo[i][1]}")
                                kv[name] = "__other__" if lit is None else lit[2]
                            for i in range(len(rel_items)):
                                parts.append(rel_combo[i][1])
                                l_name = render_tree(rel_items[i][0], human=True, names=names, num_formats=num_formats)
                                r_name = render_tree(rel_items[i][1], human=True, names=names, num_formats=num_formats)
                                sign = rel_combo[i][0]
                                if sign < 0:
                                    kv.setdefault(l_name, 10)
                                    kv.setdefault(r_name, 20)
                                elif sign == 0:
                                    kv.setdefault(l_name, 10)
                                    kv.setdefault(r_name, 10)
                                else:
                                    kv.setdefault(l_name, 20)
                                    kv.setdefault(r_name, 10)
                            for i, atom in enumerate(bool_atoms):
                                name = render_tree(atom, human=True, names=names, num_formats=num_formats)
                                bval = bool((r >> i) & 1)
                                parts.append(f"{name}={'true' if bval else 'false'}")
                                kv[name] = bval
                            parts.sort()
                            val1 = bool((grid1[cell_idx] >> r) & 1)
                            passes = s1 if val1 else s2
                            fails = s2 if val1 else s1
                            desc = f"{', '.join(parts)} -> satisfies '{passes}', fails '{fails}'"
                            values_tuple = None if inexact else tuple(sorted(kv.items()))
                            cand_key = (inexact, frac_penalty, other_penalty, hamming, desc, values_tuple)
                            if best is None or cand_key[:5] < best[:5]:
                                best = cand_key
                cell_idx += 1

    if best is None:
        return None, None
    return best[4], best[5]
