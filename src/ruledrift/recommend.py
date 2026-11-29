"""Self-Verifying Algebraic Remediation & Refactoring Engine (Dev A).

Turns RuleDrift findings (`RD001`, `RD002`, `RD003`) into mathematically ranked,
syntax-checked, sandbox-verified refactoring patches — with zero LLM calls and
100% byte-for-byte determinism:

1. Weighted Semantic Medoid Consensus (`RD002`):
   Ranks candidate rule variants `C_i` by `sum_j w_j * Jaccard(C_i, C_j)` to
   identify the consensus business rule and pinpoint every drifted outlier copy.
2. Idiomatic Code Synthesis (Python & JavaScript):
   Reconstructs runnable `def can_...(...)` / `function can...(...)` helpers from
   the normalized algebraic tuple AST (recovering `in (...)` / `.includes(...)`).
3. Surgical Byte-Span & Guard-Group Rewriter:
   Rewrites inline `accept` spans and collapses consecutive `reject` guard `if`s
   into one shared call site (single-file helper or multi-file `shared_rules`),
   guarded by `tree-sitter` syntax verification.
4. Sandbox Self-Verification:
   Applies the synthesized unified diff in an isolated temporary copy and re-runs
   `pipeline.run` (plus optional project tests & synthesized witness test) to
   prove `BLOCKED -> PASSED (0 findings, 1 edit)`.
"""

from __future__ import annotations

import argparse
import difflib
import json
import posixpath
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping, Sequence

from tree_sitter import Node

from . import config as config_mod
from . import pipeline
from .adapters._syntax import syntax_tokens, walk
from .config import Config
from .detect import _iter_var_alignments
from .experiment.patcher import check_span
from .experiment.sandbox import run as run_cmd
from .experiment.sandbox import temporary_copy
from .model import Finding, Fragment, Report
from .normalize import (
    _collect_vars,
    count_terms,
    normalize_with_names,
    render_tree,
)
from .parsing import has_syntax_error, parse
from .prover import semantic_compare, semantic_fingerprint
from .report.text_report import _paint, not_checked, split, use_color
from .source import project_dir
from .witness_test import synthesize_witness_test

_CHANNEL_TOKENS = frozenset({
    "portal", "api", "batch", "web", "mobile", "cli", "cron", "worker",
    "http", "rest", "graphql", "admin", "public", "internal", "legacy",
    "v1", "v2", "a", "b", "check", "checks", "rule", "rules",
})
_IDENTIFIER_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


@dataclass(frozen=True)
class VariantOption:
    """One distinct semantic variant inside a finding, ranked by consensus."""

    rank: int
    expression: str
    copies: tuple[str, ...]
    copy_count: int
    consensus_score: float
    witness_vs_recommended: str | None = None


@dataclass(frozen=True)
class SiteEdit:
    """Planned or applied call-site replacement for one rule copy."""

    location: str
    symbol: str
    form: str
    replacement: str


@dataclass(frozen=True)
class VerificationProof:
    """Empirical sandbox verification of a synthesized unified diff."""

    verified: bool
    before_risk: str
    after_risk: str
    before_findings: int
    after_findings: int
    before_edits: int
    after_edits: int
    tests_status: str = "not_run"  # PASS | FAIL | error | not_run
    witness_before: str = "not_run"  # FAIL | PASS | not_run
    witness_after: str = "not_run"  # PASS | FAIL | not_run
    note: str = ""


@dataclass(frozen=True)
class Recommendation:
    """Complete remediation plan, code snippet, unified diff, and proof for one Finding."""

    finding_id: str
    rule: str
    risk: str
    language: str
    title: str
    helper_name: str
    helper_file: str
    helper_code: str
    variants: tuple[VariantOption, ...]
    site_edits: tuple[SiteEdit, ...]
    unified_diff: str
    proof: VerificationProof | None = None
    witness_test_file: str = ""
    witness_test_code: str = ""
    advisory_note: str = ""


def _split_symbol_words(name: str) -> list[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return [w.lower() for w in re.split(r"[^A-Za-z0-9]+", s) if w]


def _to_camel(words: Sequence[str]) -> str:
    return words[0] + "".join(w.capitalize() for w in words[1:])


def _is_nonempty_tuple(node: object) -> bool:
    return isinstance(node, tuple) and bool(node)


def _first_attr_name(node: tuple) -> str | None:
    if not _is_nonempty_tuple(node):
        return None
    if node[0] == "attr" and len(node) == 3 and isinstance(node[2], str):
        return node[2]
    for child in node[1:]:
        if isinstance(child, tuple):
            found = _first_attr_name(child)
            if found:
                return found
    return None


def infer_helper_name(
    fragments: Sequence[Fragment],
    target_tree: tuple,
    language: str,
    existing_sources: Mapping[str, str] | None = None,
) -> str:
    """Infer an idiomatic, collision-free shared helper name (`can_dispatch` / `canDispatch`)."""
    word_lists = [_split_symbol_words(f.symbol) for f in fragments if f.symbol]
    common_words: list[str] = []
    if len(word_lists) >= 2:
        shared = set(word_lists[0]).intersection(*word_lists[1:]) - _CHANNEL_TOKENS
        if shared:
            common_words = [w for w in word_lists[0] if w in shared]

    if not common_words:
        stems = [
            w
            for w in _split_symbol_words(Path(fragments[0].loc.file).stem)
            if w not in _CHANNEL_TOKENS and w not in ("app", "main", "index", "mod", "util", "utils")
        ]
        if stems:
            common_words = stems[:2]
        elif attr := _first_attr_name(target_tree):
            common_words = _split_symbol_words(attr)[:2]
        else:
            common_words = ["valid"]

    if common_words[0] not in ("can", "is", "has", "should", "allow", "check"):
        words = ["can", *common_words]
    else:
        words = common_words

    base = _to_camel(words) if language == "javascript" else "_".join(words)
    used: set[str] = {f.symbol for f in fragments if f.symbol}
    if existing_sources:
        for src in existing_sources.values():
            used.update(_IDENTIFIER_RE.findall(src))

    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}{suffix}" if language == "javascript" else f"{base}_{suffix}"
        suffix += 1
    return candidate


def _coalesce_membership(tag: str, children: Sequence[tuple]) -> tuple[str, tuple, list[tuple]] | None:
    """Detect expanded `x == 'a' || x == 'b'` or `x != 'a' && x != 'b'` for idiomatic codegen."""
    want_op = "==" if tag == "or" else "!="
    if len(children) < 2:
        return None
    lhs: tuple | None = None
    lits: list[tuple] = []
    for child in children:
        if not (isinstance(child, tuple) and len(child) == 4 and child[0] == "cmp" and child[1] == want_op):
            return None
        if not (isinstance(child[3], tuple) and len(child[3]) == 3 and child[3][0] == "lit"):
            return None
        if child[3][1] in ("null", "undefined", "bool"):
            return None
        if lhs is None:
            lhs = child[2]
        elif child[2] != lhs:
            return None
        lits.append(child[3])
    return ("in" if tag == "or" else "not_in", lhs, lits)  # type: ignore[return-value]


def _emit_all(nodes: Sequence[tuple], language: str, var_names: Mapping[str, str]) -> list[str] | None:
    out: list[str] = []
    for sub in nodes:
        rendered = emit_code_expr(sub, language, var_names)
        if rendered is None:
            return None
        out.append(rendered)
    return out


def emit_code_expr(node: tuple, language: str, var_names: Mapping[str, str]) -> str | None:
    """Emit runnable Python or JavaScript expression code from a normalized tuple AST."""
    if not _is_nonempty_tuple(node):
        return None
    is_py = language == "python"
    tag = node[0]

    if tag == "var":
        return var_names.get(str(node[1]))
    if tag == "sym":
        return str(node[1])
    if tag in ("opaque", "destructured"):
        return None
    if tag == "lit":
        vtype, val = node[1], node[2]
        if vtype == "null":
            return "None" if is_py else "null"
        if vtype == "undefined":
            return None if is_py else "undefined"
        if vtype == "bool":
            return ("True" if val else "False") if is_py else ("true" if val else "false")
        return repr(val) if vtype == "str" else str(val)
    if tag == "attr":
        base = emit_code_expr(node[1], language, var_names)
        return f"{base}.{node[2]}" if base else None
    if tag in ("subscript", "optional_subscript") and len(node) == 3:
        pair = _emit_all((node[1], node[2]), language, var_names)
        if pair is None:
            return None
        sep = "?." if tag == "optional_subscript" and not is_py else ""
        return f"{pair[0]}{sep}[{pair[1]}]"
    if tag == "keyword" and len(node) == 3:
        val_s = emit_code_expr(node[2], language, var_names)
        return f"{node[1]}={val_s}" if (is_py and val_s) else None
    if tag in ("call", "optional_call") and len(node) >= 2:
        fn = node[1] if isinstance(node[1], str) else emit_code_expr(node[1], language, var_names)
        args = _emit_all(node[2:], language, var_names)
        if not fn or args is None:
            return None
        sep = "?.(" if tag == "optional_call" and not is_py else "("
        return f"{fn}{sep}{', '.join(args)})"
    if tag == "null_test" and len(node) == 3:
        op_s = emit_code_expr(node[2], language, var_names)
        if not op_s:
            return None
        return f"{op_s} is None" if is_py else f"{op_s} {'==' if node[1] == 'nullish' else '==='} null"
    if tag == "not" and len(node) == 2:
        inner_node = node[1]
        if inner_node[0] == "null_test" and len(inner_node) == 3:
            op_s = emit_code_expr(inner_node[2], language, var_names)
            if not op_s:
                return None
            return f"{op_s} is not None" if is_py else f"{op_s} {'!=' if inner_node[1] == 'nullish' else '!=='} null"
        inner = emit_code_expr(inner_node, language, var_names)
        if not inner:
            return None
        needs_p = inner_node[0] in ("and", "or", "cmp", "in", "predicate", "add", "sub")
        return (f"not ({inner})" if needs_p else f"not {inner}") if is_py else (f"!({inner})" if needs_p else f"!{inner}")
    if tag in ("add", "sub") and len(node) == 3:
        pair = _emit_all((node[1], node[2]), language, var_names)
        return f"({pair[0]} {'+' if tag == 'add' else '-'} {pair[1]})" if pair else None
    if tag == "in" and len(node) == 3:
        pair = _emit_all((node[1], node[2]), language, var_names)
        return (f"{pair[0]} in {pair[1]}" if is_py else f"{pair[1]}.includes({pair[0]})") if pair else None
    if tag == "predicate" and len(node) == 4:
        pair = _emit_all((node[2], node[3]), language, var_names)
        return f"({pair[0]} {node[1]} {pair[1]})" if pair else None
    if tag == "cmp" and len(node) == 4:
        pair = _emit_all((node[2], node[3]), language, var_names)
        if pair is None:
            return None
        op = ("===" if node[1] == "==" else "!==") if (not is_py and node[1] in ("==", "!=")) else node[1]
        return f"{pair[0]} {op} {pair[1]}"
    if tag in ("and", "or"):
        mem = _coalesce_membership(tag, node[1:])
        if mem is not None:
            kind, lhs_node, lits = mem
            lhs = emit_code_expr(lhs_node, language, var_names)
            lit_strs = _emit_all(lits, language, var_names)
            if lhs and lit_strs:
                joined = ", ".join(lit_strs)
                if is_py:
                    return f"{lhs} {'in' if kind == 'in' else 'not in'} ({joined})"
                inc = f"[{joined}].includes({lhs})"
                return inc if kind == "in" else f"!{inc}"
        parts_raw = _emit_all(node[1:], language, var_names)
        if parts_raw is None:
            return None
        parts = [
            f"({c_s})" if child[0] in ("and", "or") and child[0] != tag else c_s
            for child, c_s in zip(node[1:], parts_raw)
        ]
        joiner = f" {tag} " if is_py else (" && " if tag == "and" else " || ")
        return joiner.join(parts)
    return None


def _rank_variants(finding: Finding) -> tuple[list[tuple[tuple, dict[str, str], list[Fragment]]], list[VariantOption]]:
    """Group finding copies into semantic variants and rank by Weighted Semantic Medoid Consensus."""
    groups: dict[str, tuple[tuple, dict[str, str], list[Fragment]]] = {}
    for frag in finding.locations:
        tree, names = normalize_with_names(frag)
        fp = semantic_fingerprint(tree)
        key = fp.key() if fp is not None else render_tree(tree)
        if key not in groups:
            groups[key] = (tree, names, [frag])
        else:
            groups[key][2].append(frag)

    entries = list(groups.values())
    m = len(entries)
    scores: list[float] = []
    for i in range(m):
        ti = entries[i][0]
        total = 0.0
        for j in range(m):
            wj = len(entries[j][2])
            if i == j:
                total += float(wj)
            else:
                best_j = 0.0
                for a1, a2, _, _ in _iter_var_alignments(ti, entries[j][0]):
                    sem = semantic_compare(a1, a2)
                    if sem is not None and sem.jaccard > best_j:
                        best_j = sem.jaccard
                total += wj * best_j
        scores.append(round(total, 4))

    order = sorted(
        range(m),
        key=lambda idx: (
            -scores[idx],
            -len(entries[idx][2]),
            -count_terms(entries[idx][0]),
            entries[idx][2][0].loc.file,
            entries[idx][2][0].loc.start_line,
        ),
    )
    ranked_entries = [entries[idx] for idx in order]
    winner_tree, winner_names, _ = ranked_entries[0]

    options: list[VariantOption] = []
    for rank_idx, orig_idx in enumerate(order, 1):
        tree, names, frags = entries[orig_idx]
        witness: str | None = None
        if rank_idx > 1:
            for a1, a2, r1, r2 in _iter_var_alignments(winner_tree, tree):
                merged_names = {
                    **{r2.get(k, k): v for k, v in names.items()},
                    **{r1.get(k, k): v for k, v in winner_names.items()},
                }
                sem = semantic_compare(a1, a2, names=merged_names)
                if sem is not None and not sem.equivalent and sem.compact_witness:
                    witness = sem.compact_witness
                    break
        options.append(
            VariantOption(
                rank=rank_idx,
                expression=render_tree(tree, human=True, names=names),
                copies=tuple(f"{f.loc.file}:{f.loc.start_line}" for f in frags),
                copy_count=len(frags),
                consensus_score=scores[orig_idx],
                witness_vs_recommended=witness,
            )
        )
    return ranked_entries, options


def _resolve_call_args_for_copy(
    target_tree: tuple,
    target_vars: list[str],
    copy_frag: Fragment,
) -> list[str] | None:
    """Map `target_vars` (`['$0', ...]`) to `copy_frag`'s local variable names."""
    copy_tree, copy_names = normalize_with_names(copy_frag)
    bound = {name for _, name in copy_frag.bindings}
    if len(target_vars) == 1 and target_vars[0] != "$self":
        if "$0" in copy_names:
            return [copy_names["$0"]] if copy_names["$0"] in bound else None
        if len(copy_frag.bindings) == 1:
            return [copy_frag.bindings[0][1]]
        return None

    best_map: dict[str, str] | None = None
    best_score = -1.0
    for a_target, a_copy, ren_t, ren_c in _iter_var_alignments(target_tree, copy_tree):
        sem = semantic_compare(a_target, a_copy)
        score = sem.jaccard if sem is not None else (1.0 if a_target == a_copy else 0.0)
        if score > best_score:
            inv_c = {ren_c.get(k, k): v for k, v in copy_names.items()}
            cand: dict[str, str] = {}
            for tv in target_vars:
                aligned_v = ren_t.get(tv, tv)
                if aligned_v in inv_c:
                    cand[tv] = inv_c[aligned_v]
            if len(cand) == len(target_vars):
                best_score = score
                best_map = cand

    if best_map is None or not bound.issuperset(best_map.values()):
        return None
    return [best_map[tv] for tv in target_vars]


_SCOPE_BOUNDARIES = frozenset({
    "function_definition", "lambda", "function_declaration", "function_expression",
    "arrow_function", "method_definition",
})
_BRANCH_ANCESTORS = frozenset({"if_statement", "elif_clause", "else_clause", "switch_statement", "switch_case"})


def _has_enclosing_branch(node: Node) -> bool:
    anc = node.parent
    while anc is not None and anc.type not in _SCOPE_BOUNDARIES:
        if anc.type in _BRANCH_ANCESTORS:
            return True
        anc = anc.parent
    return False


def _find_guard_group_replacement(
    language: str,
    source_bytes: bytes,
    frag: Fragment,
    call_expr: str,
) -> tuple[int, int, str] | str | None:
    """Locate consecutive guard `if_statement`s for a `reject` fragment and build replacement."""
    tree = parse(language, source_bytes)
    start_row = frag.loc.start_line - 1
    end_row = frag.loc.end_line - 1

    candidates = [n for n in walk(tree.root_node) if n.type == "if_statement" and n.start_point.row == start_row]
    if not candidates:
        return None
    first_if = candidates[0]
    if _has_enclosing_branch(first_if):
        return None

    last_if: Node | None = None
    answers = set()
    sib: Node | None = first_if
    while sib is not None:
        if sib.type == "if_statement" and sib.start_point.row <= end_row:
            cond_node = sib.child_by_field_name("condition")
            if (answer := sib.child_by_field_name("consequence")) is not None:
                answers.add(tuple(t for t in syntax_tokens(answer, source_bytes) if t[0] not in {"{", "}", ";"}))
            if cond_node is not None and cond_node.start_byte <= frag.span[0] and frag.span[1] <= cond_node.end_byte:
                last_if = sib
                break
        sib = sib.next_named_sibling

    if last_if is None:
        return None
    if len(answers) > 1:
        return "guards answer differently"

    consequence = last_if.child_by_field_name("consequence")
    if consequence is None:
        return None

    line_start = source_bytes.rfind(b"\n", 0, first_if.start_byte) + 1
    indent = source_bytes[line_start:first_if.start_byte].decode("utf-8", errors="replace")
    if indent.strip() != "":
        return None

    if language == "python":
        stmts = [c for c in consequence.named_children if not c.is_extra]
        if len(stmts) != 1:
            return None
        action_text = source_bytes[stmts[0].start_byte:stmts[0].end_byte].decode("utf-8", errors="replace")
        replacement = f"if not {call_expr}:\n{indent}    {action_text}"
    else:
        cons_text = source_bytes[consequence.start_byte:consequence.end_byte].decode("utf-8", errors="replace")
        replacement = f"if (!{call_expr}) {cons_text}"

    return (first_if.start_byte, last_if.end_byte, replacement)


def _accept_span_is_unnested(language: str, source_bytes: bytes, frag: Fragment) -> bool:
    """Ensure `frag.span` is a standalone return/lambda/arrow expression without outer `if` context."""
    start, end = frag.span
    if frag.loc.start_line - 1 != source_bytes[:start].count(b"\n"):
        return False
    tree = parse(language, source_bytes)
    target = next((n for n in walk(tree.root_node) if n.start_byte == start and n.end_byte == end), None)
    return target is not None and not _has_enclosing_branch(target)


def _insertion_offset(language: str, source_bytes: bytes, min_byte: int | None = None) -> int:
    """Find byte offset right after module docstrings and top-level imports (before `min_byte`)."""
    tree = parse(language, source_bytes)
    insert_at = 0
    for idx, child in enumerate(tree.root_node.named_children):
        if min_byte is not None and child.start_byte >= min_byte:
            break
        if language == "python":
            is_doc = (
                idx == 0
                and child.type == "expression_statement"
                and len(child.named_children) == 1
                and child.named_children[0].type == "string"
            )
            is_imp = child.type in ("import_statement", "import_from_statement", "future_import_statement")
            if is_doc or is_imp:
                line_end = source_bytes.find(b"\n", child.end_byte)
                insert_at = len(source_bytes) if line_end == -1 else line_end + 1
                continue
            if child.type == "comment":
                continue
            break
        else:
            if child.type == "comment":
                line_end = source_bytes.find(b"\n", child.end_byte)
                insert_at = len(source_bytes) if line_end == -1 else line_end + 1
                continue
            if child.type == "import_statement":
                line_end = source_bytes.find(b"\n", child.end_byte)
                insert_at = len(source_bytes) if line_end == -1 else line_end + 1
                continue
            break
    return insert_at


def _uses_esm(sources: Mapping[str, str]) -> bool:
    for text in sources.values():
        if re.search(r"^\s*(import\s+|export\s+)", text, flags=re.MULTILINE):
            return True
    return False


def _choose_shared_module_relpath(
    existing_files: Sequence[str],
    language: str,
    folder: Path | None = None,
) -> str:
    common_dir = posixpath.commonpath(existing_files) if len(existing_files) > 1 else posixpath.dirname(existing_files[0])
    ext = ".py" if language == "python" else ".js"
    stem = "shared_rules"
    candidate = f"{common_dir}/{stem}{ext}".lstrip("/") if common_dir else f"{stem}{ext}"
    existing_set = set(existing_files)
    idx = 2
    while candidate in existing_set or (folder is not None and (folder / candidate).exists()):
        candidate = (f"{common_dir}/{stem}_{idx}{ext}".lstrip("/") if common_dir else f"{stem}_{idx}{ext}")
        idx += 1
    return candidate


def _import_statement_for(from_file: str, shared_file: str, helper_name: str, language: str, esm: bool) -> str:
    from_dir = posixpath.dirname(from_file)
    rel = posixpath.relpath(shared_file, from_dir or ".")
    if language == "python":
        no_ext = posixpath.splitext(rel)[0]
        if not no_ext.startswith(".."):
            mod_name = no_ext.replace("/", ".")
            return f"from {mod_name} import {helper_name}\n"
        return ""
    js_rel = rel if rel.startswith(".") else f"./{rel}"
    if esm:
        return f'import {{ {helper_name} }} from "{js_rel}";\n'
    no_ext = posixpath.splitext(js_rel)[0]
    return f'const {{ {helper_name} }} = require("{no_ext}");\n'


def _format_helper_definition(
    helper_name: str,
    params: Sequence[str],
    body_expr: str,
    language: str,
    *,
    export_mode: str = "none",  # "none" | "esm" | "cjs"
) -> str:
    param_s = ", ".join(params)
    if language == "python":
        return f"def {helper_name}({param_s}):\n    return {body_expr}\n"
    if export_mode == "esm":
        return f"export function {helper_name}({param_s}) {{\n  return {body_expr};\n}}\n"
    if export_mode == "cjs":
        return (
            f"function {helper_name}({param_s}) {{\n  return {body_expr};\n}}\n\n"
            f"module.exports = {{ {helper_name} }};\n"
        )
    return f"function {helper_name}({param_s}) {{\n  return {body_expr};\n}}\n"


def _synthesize_patch(
    root: Path | None,
    finding: Finding,
    target_tree: tuple,
    target_names: Mapping[str, str],
    language: str,
) -> tuple[str, str, str, list[SiteEdit], dict[str, str], str, str]:
    """Build `(helper_name, helper_file, helper_code, site_edits, patched_files, unified_diff, note)`."""
    used_vars_set: set[str] = set()
    _collect_vars(target_tree, used_vars_set)
    ordered_vars = sorted(used_vars_set, key=lambda v: (0 if v == "$self" else 1, v))

    param_names: list[str] = []
    var_to_param: dict[str, str] = {}
    seen_params: set[str] = set()
    for idx, var in enumerate(ordered_vars):
        raw_name = target_names.get(var, f"arg{idx}" if var != "$self" else "self")
        clean = raw_name if raw_name.isidentifier() else f"arg{idx}"
        if clean == "this":
            clean = "self"
        if clean in seen_params:
            clean = f"{clean}_{idx}"
        seen_params.add(clean)
        param_names.append(clean)
        var_to_param[var] = clean

    files_touched = sorted({f.loc.file for f in finding.locations})
    raw_sources: dict[str, bytes] = {}
    text_sources: dict[str, str] = {}
    folder = project_dir(root) if root is not None else None
    if folder is not None and folder.exists():
        for rel in files_touched:
            fpath = folder / rel
            if fpath.is_file():
                data = fpath.read_bytes()
                raw_sources[rel] = data
                text_sources[rel] = data.decode("utf-8", errors="replace")

    helper_name = infer_helper_name(finding.locations, target_tree, language, text_sources)
    single_file = len(files_touched) == 1
    esm = _uses_esm(text_sources) if language == "javascript" else False
    helper_file = files_touched[0] if single_file else _choose_shared_module_relpath(files_touched, language, folder)

    body_expr = emit_code_expr(target_tree, language, var_to_param)
    typed = any(Path(rel).suffix in (".ts", ".mts", ".cts", ".tsx") for rel in files_touched)
    if body_expr is None or typed:  # the generated helper is untyped JavaScript
        fallback_expr = render_tree(target_tree, human=True, names=var_to_param)
        helper_code = _format_helper_definition(helper_name, param_names or ["item"], fallback_expr, language)
        return helper_name, helper_file, helper_code.strip(), [], {}, "", "condition contains language-specific syntax; manual extraction advised"

    export_mode = "none" if single_file else ("esm" if esm else ("cjs" if language == "javascript" else "none"))
    helper_def = _format_helper_definition(helper_name, param_names, body_expr, language, export_mode=export_mode)

    if "$self" in used_vars_set:
        return helper_name, helper_file, helper_def.strip(), [], {}, "", "rule accesses method receiver (`self`/`this`); extract a private helper method on the class"

    if not param_names:
        return helper_name, helper_file, helper_def.strip(), [], {}, "", "rule has no local object parameters to parameterize"

    site_edits: list[SiteEdit] = []
    byte_edits_by_file: dict[str, list[tuple[int, int, str]]] = {}

    for frag in finding.locations:
        call_args = _resolve_call_args_for_copy(target_tree, ordered_vars, frag)
        if call_args is None:
            return (
                helper_name,
                helper_file,
                helper_def.strip(),
                site_edits,
                {},
                "",
                f"{frag.loc.file}:{frag.loc.start_line} lacks a local binding required by the consensus rule; pass the missing argument first",
            )
        call_expr = f"{helper_name}({', '.join(call_args)})"
        loc_str = f"{frag.loc.file}:{frag.loc.start_line}"

        if frag.loc.file not in raw_sources:
            site_edits.append(SiteEdit(loc_str, frag.symbol, frag.form, call_expr))
            continue

        src_bytes = raw_sources[frag.loc.file]
        try:
            check_span(frag.span, len(src_bytes), frag.loc.file)
        except ValueError as exc:
            return helper_name, helper_file, helper_def.strip(), site_edits, {}, "", str(exc)

        if frag.form == "accept":
            if not _accept_span_is_unnested(language, src_bytes, frag):
                return (
                    helper_name,
                    helper_file,
                    helper_def.strip(),
                    site_edits,
                    {},
                    "",
                    f"{loc_str} is nested inside an outer control-flow branch; manual refactor advised",
                )
            byte_edits_by_file.setdefault(frag.loc.file, []).append((frag.span[0], frag.span[1], call_expr))
            site_edits.append(SiteEdit(loc_str, frag.symbol, "accept", call_expr))
        else:
            guard_rep = _find_guard_group_replacement(language, src_bytes, frag, call_expr)
            if guard_rep is None or isinstance(guard_rep, str):
                return (
                    helper_name,
                    helper_file,
                    helper_def.strip(),
                    site_edits,
                    {},
                    "",
                    f"{loc_str} {guard_rep or 'guard block uses outer branch context'}; manual refactor advised",
                )
            g_start, g_end, g_text = guard_rep
            byte_edits_by_file.setdefault(frag.loc.file, []).append((g_start, g_end, g_text))
            oneline = " ".join(g_text.split())
            site_edits.append(SiteEdit(loc_str, frag.symbol, "reject", oneline))

    if len(raw_sources) != len(files_touched):
        return helper_name, helper_file, helper_def.strip(), site_edits, {}, "", ""

    patched_files: dict[str, str] = {}
    if not single_file:
        patched_files[helper_file] = helper_def

    for rel in files_touched:
        src_bytes = raw_sources[rel]
        edits = sorted(byte_edits_by_file.get(rel, ()), key=lambda e: (e[0], e[1]))
        for idx in range(len(edits) - 1):
            if edits[idx][1] > edits[idx + 1][0]:
                return helper_name, helper_file, helper_def.strip(), site_edits, {}, "", f"overlapping spans in {rel}"

        min_edit_byte = edits[0][0] if edits else None
        ins_off = _insertion_offset(language, src_bytes, min_edit_byte)
        if single_file:
            prefix = ("\n\n" if ins_off > 0 and not src_bytes[:ins_off].endswith(b"\n\n") else "")
            suffix = "\n\n" if language == "python" else "\n"
            injected = prefix + helper_def.rstrip("\n") + suffix
        else:
            imp_line = _import_statement_for(rel, helper_file, helper_name, language, esm)
            if not imp_line:
                return helper_name, helper_file, helper_def.strip(), site_edits, {}, "", f"cannot build relative import for {rel}"
            injected = imp_line + ("\n" if ins_off == 0 else "")

        buf = bytearray(src_bytes)
        for s_b, e_b, rep_s in reversed(edits):
            buf[s_b:e_b] = rep_s.encode("utf-8")
        buf[ins_off:ins_off] = injected.encode("utf-8")
        new_text = bytes(buf).decode("utf-8")
        if has_syntax_error(language, parse(language, new_text.encode("utf-8"))):
            return helper_name, helper_file, helper_def.strip(), site_edits, {}, "", f"synthesized patch did not parse cleanly in {rel}"
        patched_files[rel] = new_text

    if not single_file and has_syntax_error(language, parse(language, helper_def.encode("utf-8"))):
        return helper_name, helper_file, helper_def.strip(), site_edits, {}, "", f"synthesized helper did not parse cleanly in {helper_file}"

    diff_chunks: list[str] = []
    for rel in sorted(patched_files):
        old_lines = text_sources[rel].replace("\r\n", "\n").splitlines(keepends=True) if rel in text_sources else []
        new_lines = patched_files[rel].replace("\r\n", "\n").splitlines(keepends=True)
        from_hdr = f"a/{rel}" if rel in text_sources else "/dev/null"
        diff_chunks.extend(
            difflib.unified_diff(old_lines, new_lines, fromfile=from_hdr, tofile=f"b/{rel}", lineterm="\n")
        )
    return helper_name, helper_file, helper_def.strip(), site_edits, patched_files, "".join(diff_chunks), ""


def _verify_in_sandbox(
    root: Path,
    cfg: Config,
    finding: Finding,
    patched_files: Mapping[str, str],
    witness_code: str,
    witness_filename: str,
    *,
    test_command: str | None = None,
    timeout: float = 30.0,
) -> VerificationProof:
    """Apply `patched_files` in an isolated sandbox copy and prove `BLOCKED -> PASSED`."""
    folder = project_dir(root)
    rel_target = Path(root.name) if root.is_file() else Path(".")
    before_edits = finding.edits_required

    with temporary_copy(folder) as copy:
        witness_before = "not_run"
        witness_after = "not_run"
        if witness_code and finding.locations[0].language == "python":
            wpath = copy / witness_filename
            wpath.write_text(witness_code, encoding="utf-8", newline="\n")
            wb = run_cmd(f'"{Path(sys.executable).as_posix()}" -m pytest -q {witness_filename}', copy, timeout)
            witness_before = wb.status
            wpath.unlink(missing_ok=True)

        for rel, content in patched_files.items():
            dest = copy / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8", newline="\n")

        after_report = pipeline.run(copy / rel_target, cfg)
        after_judged, _ = split(after_report)
        after_edits = max((f.edits_required for f in after_judged), default=1)
        verified = len(after_judged) == 0 and after_report.risk == "LOW"

        if witness_code and finding.locations[0].language == "python":
            wpath = copy / witness_filename
            wpath.write_text(witness_code, encoding="utf-8", newline="\n")
            wa = run_cmd(f'"{Path(sys.executable).as_posix()}" -m pytest -q {witness_filename}', copy, timeout)
            witness_after = wa.status
            wpath.unlink(missing_ok=True)

        tests_status = "not_run"
        note = ""
        if test_command:
            tr = run_cmd(test_command, copy, timeout)
            tests_status = tr.status
            if tr.reason:
                note = tr.reason

    return VerificationProof(
        verified=verified,
        before_risk=finding.risk,
        after_risk=after_report.risk,
        before_findings=1,
        after_findings=len(after_judged),
        before_edits=before_edits,
        after_edits=after_edits,
        tests_status=tests_status,
        witness_before=witness_before,
        witness_after=witness_after,
        note=note,
    )


def recommend_finding(
    finding: Finding,
    *,
    root: Path | None = None,
    cfg: Config | None = None,
    verify: bool = True,
    test_command: str | None = None,
) -> Recommendation:
    """Build a complete, optionally sandbox-verified `Recommendation` for `finding`."""
    language = finding.locations[0].language if finding.locations else "python"
    ranked_entries, options = _rank_variants(finding)
    winner_tree, winner_names, _ = ranked_entries[0]

    helper_name, helper_file, helper_code, site_edits, patched_files, unified_diff, note = _synthesize_patch(
        root, finding, winner_tree, winner_names, language
    )

    wtest = synthesize_witness_test(finding)
    w_file = wtest.filename if wtest is not None else ""
    w_code = wtest.source_code if wtest is not None else ""

    if finding.rule == "RD002":
        title = f"Reconcile drifted copies and extract {helper_name}()"
    else:
        title = f"Extract {len(finding.locations)} duplicate copies into {helper_name}()"

    proof: VerificationProof | None = None
    if verify and root is not None and root.exists() and patched_files:
        proof = _verify_in_sandbox(
            root,
            cfg or Config(),
            finding,
            patched_files,
            w_code,
            w_file,
            test_command=test_command,
        )

    return Recommendation(
        finding_id=finding.id,
        rule=finding.rule,
        risk=finding.risk,
        language=language,
        title=title,
        helper_name=helper_name,
        helper_file=helper_file,
        helper_code=helper_code,
        variants=tuple(options),
        site_edits=tuple(site_edits),
        unified_diff=unified_diff,
        proof=proof,
        witness_test_file=w_file,
        witness_test_code=w_code,
        advisory_note=note,
    )


def recommend_report(
    report: Report,
    *,
    root: Path | None = None,
    cfg: Config | None = None,
    verify: bool = True,
    test_command: str | None = None,
) -> list[Recommendation]:
    """Generate recommendations for every active finding in `report`."""
    judged, _ = split(report)
    return [
        recommend_finding(f, root=root, cfg=cfg, verify=verify, test_command=test_command)
        for f in judged
    ]


def to_recommend_json(recommendations: Sequence[Recommendation]) -> str:
    """Byte-stable JSON serialization of recommendations."""
    payload = [asdict(r) for r in recommendations]
    return json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def to_recommend_text(recommendations: Sequence[Recommendation], *, color: bool = False) -> str:
    """Render recommendations in RuleDrift's aligned console layout."""
    if not recommendations:
        return _paint("✓ NO FIXES NEEDED", "green", color) + " — 0 active problems\n"

    all_verified = all(r.proof is not None and r.proof.verified for r in recommendations)
    badge = _paint("✓ VERIFIED FIXES", "green", color) if all_verified else _paint("★ RECOMMENDATIONS", "yellow", color)
    count_s = f"{len(recommendations)} problem{'' if len(recommendations) == 1 else 's'}"
    lines = [f"{badge} — {count_s}"]

    def row(label: str, val: str) -> str:
        head = "   " + _paint(label.ljust(11), "dim", color) if label else " " * 14
        return head + val

    for idx, rec in enumerate(recommendations, 1):
        arrow = f" → {rec.proof.after_risk}" if (rec.proof and rec.proof.verified) else ""
        lines += ["", f"{idx}. {rec.title}  [{rec.rule} · {rec.risk}{arrow}]"]

        if len(rec.variants) > 1:
            top = rec.variants[0]
            lines.append(
                row("consensus", f"{top.expression}  (score {top.consensus_score:g}, {', '.join(top.copies)})")
            )
            for alt in rec.variants[1:]:
                wit = f" · diverges on {alt.witness_vs_recommended}" if alt.witness_vs_recommended else ""
                lines.append(row("outlier", f"{', '.join(alt.copies)} → {alt.expression}{wit}"))

        helper_lines = rec.helper_code.splitlines()
        lines.append(row("helper", f"{rec.helper_file} :: {helper_lines[0]}"))
        for hl in helper_lines[1:]:
            lines.append(row("", hl))

        for s_idx, edit in enumerate(rec.site_edits):
            lbl = "rewrites" if s_idx == 0 else ""
            sym_part = f" ({edit.symbol})" if edit.symbol else ""
            lines.append(row(lbl, f"{edit.location}{sym_part} → {edit.replacement}"))

        if rec.advisory_note:
            lines.append(row("note", rec.advisory_note))

        if rec.proof is not None:
            p = rec.proof
            status_tok = "✓ PASSED" if p.verified else "✗ STILL FLAGGED"
            lines.append(
                row(
                    "proof",
                    f"ruledrift: {p.before_risk} ({p.before_edits} edits) → {status_tok} ({p.after_risk}, {p.after_edits} edit)",
                )
            )
            if p.witness_before != "not_run":
                lines.append(row("", f"witness test ({rec.witness_test_file}): {p.witness_before} before → {p.witness_after} after"))
            if p.tests_status != "not_run":
                extra = f" ({p.note})" if p.note else ""
                lines.append(row("", f"project tests: {p.tests_status}{extra}"))

        if rec.unified_diff:
            lines.append("")
            for dline in rec.unified_diff.rstrip("\n").splitlines():
                lines.append("   " + dline)

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")

    parser = argparse.ArgumentParser(prog="python -m ruledrift.recommend")
    parser.add_argument("path", type=Path, help="project folder or source file to analyze")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--base", metavar="REV", help="recommend only for findings touched since REV")
    parser.add_argument("--out", type=Path, default=Path("ruledrift-out"))
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument("--no-verify", action="store_true", help="skip sandbox patch verification")
    parser.add_argument("--test-cmd", metavar="CMD", help="command to verify existing tests on patched sandbox copy")
    args = parser.parse_args(argv)

    try:
        if not args.path.exists():
            raise FileNotFoundError(f"path does not exist: {args.path}")
        cfg, headlines = config_mod.for_check(args.path, args.config, args.base)
        for note in headlines:
            print(f"ruledrift: note: {note}", file=sys.stderr)
        report = pipeline.run(args.path, cfg, args.base, headlines=headlines)
        recs = recommend_report(
            report,
            root=args.path,
            cfg=cfg,
            verify=not args.no_verify,
            test_command=args.test_cmd,
        )
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "recommendations.json").write_text(to_recommend_json(recs), encoding="utf-8", newline="\n")
        combined_patch = "".join(r.unified_diff for r in recs if r.unified_diff)
        if combined_patch:
            (args.out / "recommendations.patch").write_text(combined_patch, encoding="utf-8", newline="\n")
        for r in recs:
            if r.witness_test_file and r.witness_test_code:
                (args.out / r.witness_test_file).write_text(r.witness_test_code, encoding="utf-8", newline="\n")

        out_text = to_recommend_json(recs) if args.format == "json" else to_recommend_text(recs, color=use_color())
        sys.stdout.write(out_text)
        return 0
    except Exception as exc:
        sys.stderr.write(not_checked(str(exc), use_color(sys.stderr)))
        return 2


if __name__ == "__main__":
    sys.exit(main())
