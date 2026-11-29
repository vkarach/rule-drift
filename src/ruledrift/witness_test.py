"""Self-Proving Bug Reports: deterministic executable witness-test synthesizer.

Given an `RD002` (drifted rule) `Finding`, uses `prover.semantic_compare` to
extract the exact concrete counterexample payload where two copies of the same
business rule disagree, and generates a runnable unit test (`pytest` for Python,
`node:test` for JavaScript) that exposes the Green CI lie immediately on execution.

100% deterministic, zero LLM calls, pure Python stdlib.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .model import Finding, Fragment
from .normalize import normalize
from .experiment.patcher import is_javascript
from .prover import semantic_compare


@dataclass(frozen=True)
class WitnessTest:
    """Synthesized executable regression test proving two rule copies diverge."""

    finding_id: str
    language: str
    filename: str
    source_code: str
    frag_a: Fragment
    frag_b: Fragment
    payload: dict[str, object]
    diff_formula: str | None


def _module_from_relpath(rel_path: str) -> str:
    p = Path(rel_path)
    parts = list(p.with_suffix("").parts)
    return ".".join(parts)


def _safe_ident(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", name)
    return cleaned or "rule"


def _is_simple_attr_payload(payload: dict[str, object]) -> bool:
    return bool(payload) and all(k.isidentifier() for k in payload)


def _select_diverging_pair(
    finding: Finding,
) -> tuple[Fragment, Fragment, dict[str, object], str | None] | None:
    """Deterministically find the first pair of fragments in `finding` with a clean witness."""
    frags = list(finding.locations)
    for i in range(len(frags)):
        t1 = normalize(frags[i])
        for j in range(i + 1, len(frags)):
            t2 = normalize(frags[j])
            sem = semantic_compare(t1, t2)
            if sem is None or sem.equivalent or not sem.witness_values:
                continue
            payload = dict(sem.witness_values)
            if _is_simple_attr_payload(payload):
                return frags[i], frags[j], payload, sem.diff_formula
    return None


def _render_python_test(
    finding: Finding,
    frag_a: Fragment,
    frag_b: Fragment,
    payload: dict[str, object],
    diff_formula: str | None,
) -> str:
    mod_a = _module_from_relpath(frag_a.loc.file)
    mod_b = _module_from_relpath(frag_b.loc.file)
    sym_a = frag_a.symbol
    sym_b = frag_b.symbol
    alias_a = f"{_safe_ident(sym_a)}_a"
    alias_b = f"{_safe_ident(sym_b)}_b"

    kwargs_lines = ",\n        ".join(f"{k}={v!r}" for k, v in sorted(payload.items()))
    formula_comment = f"# Diverges when: {diff_formula}\n" if diff_formula else ""

    lines = [
        f'"""Auto-synthesized RuleDrift witness test for finding {finding.id} ({finding.rule})."""',
        "",
        "from types import SimpleNamespace",
        "",
        f"from {mod_a} import {sym_a} as {alias_a}",
        f"from {mod_b} import {sym_b} as {alias_b}",
        "",
        "",
        f"def test_ruledrift_witness_{_safe_ident(finding.id)}() -> None:",
        f"    # Proves {frag_a.loc.file}:{frag_a.loc.start_line} ({sym_a}) and "
        f"{frag_b.loc.file}:{frag_b.loc.start_line} ({sym_b}) disagree on a concrete input.",
    ]
    if formula_comment:
        lines.append(f"    {formula_comment.rstrip()}")
    lines.extend(
        [
            "    payload = SimpleNamespace(",
            f"        {kwargs_lines},",
            "    )",
            f"    res_a = {alias_a}(payload)",
            f"    res_b = {alias_b}(payload)",
            "    assert res_a == res_b, (",
            f'        f"RuleDrift {finding.id}: {frag_a.loc.file}:{frag_a.loc.start_line} ({sym_a})={{res_a!r}} '
            f'!= {frag_b.loc.file}:{frag_b.loc.start_line} ({sym_b})={{res_b!r}} on {{payload}}"'
            "    )",
            "",
        ]
    )
    return "\n".join(lines)


def _render_js_test(
    finding: Finding,
    frag_a: Fragment,
    frag_b: Fragment,
    payload: dict[str, object],
    diff_formula: str | None,
) -> str:
    sym_a = frag_a.symbol
    sym_b = frag_b.symbol
    alias_a = f"{_safe_ident(sym_a)}_a"
    alias_b = f"{_safe_ident(sym_b)}_b"
    rel_a = "./" + frag_a.loc.file.removeprefix("./")
    rel_b = "./" + frag_b.loc.file.removeprefix("./")
    payload_json = json.dumps(payload, sort_keys=True, indent=2)
    indented_payload = payload_json.replace("\n", "\n  ")

    lines = [
        f"// Auto-synthesized RuleDrift witness test for finding {finding.id} ({finding.rule}).",
        'import test from "node:test";',
        'import assert from "node:assert/strict";',
        f'import {{ {sym_a} as {alias_a} }} from "{rel_a}";',
        f'import {{ {sym_b} as {alias_b} }} from "{rel_b}";',
        "",
        f'test("RuleDrift witness {finding.id}: {sym_a} vs {sym_b}", () => {{',
    ]
    if diff_formula:
        lines.append(f"  // Diverges when: {diff_formula}")
    lines.extend(
        [
            f"  const payload = {indented_payload};",
            f"  const resA = {alias_a}(payload);",
            f"  const resB = {alias_b}(payload);",
            "  assert.equal(",
            "    resA,",
            "    resB,",
            f'    `RuleDrift {finding.id}: {frag_a.loc.file}:{frag_a.loc.start_line} ({sym_a})=${{resA}} ` +',
            f'    `!= {frag_b.loc.file}:{frag_b.loc.start_line} ({sym_b})=${{resB}}`',
            "  );",
            "});",
            "",
        ]
    )
    return "\n".join(lines)


def synthesize_witness_test(finding: Finding) -> WitnessTest | None:
    """Synthesize a runnable Python (`pytest`) or JavaScript (`node:test`) witness test.

    Returns `None` if the finding is not drifted, lacks named callable symbols,
    or its witness cannot be represented as simple object attributes.
    """
    if finding.rule != "RD002" or len(finding.locations) < 2:
        return None

    selected = _select_diverging_pair(finding)
    if selected is None:
        return None
    frag_a, frag_b, payload, diff_formula = selected
    if not frag_a.symbol or not frag_b.symbol:
        return None

    lang = frag_a.language
    fid = _safe_ident(finding.id)
    if lang == "python":
        code = _render_python_test(finding, frag_a, frag_b, payload, diff_formula)
        filename = f"test_ruledrift_witness_{fid}.py"
    elif is_javascript(frag_a):
        code = _render_js_test(finding, frag_a, frag_b, payload, diff_formula)
        filename = f"ruledrift_witness_{fid}.test.mjs"
    else:
        return None

    return WitnessTest(
        finding_id=finding.id,
        language=lang,
        filename=filename,
        source_code=code,
        frag_a=frag_a,
        frag_b=frag_b,
        payload=payload,
        diff_formula=diff_formula,
    )
