"""Tests proving Self-Proving Witness Tests execute and catch Green CI Lies live."""

import subprocess
import sys
from pathlib import Path

from ruledrift.adapters import extract
from ruledrift.detect import detect
from ruledrift.parsing import parse
from ruledrift.witness_test import synthesize_witness_test


def test_synthesized_python_witness_test_fails_live_against_green_ci_drift(tmp_path: Path):
    # Create a realistic drifted project where existing CI tests PASS 100%!
    (tmp_path / "portal.py").write_text(
        "def portal_check(order):\n"
        "    return order.ready and not order.hold and (order.vip or order.paid)\n",
        encoding="utf-8",
    )
    (tmp_path / "api.py").write_text(
        "def api_check(req):\n"
        "    return (req.vip and req.ready) or (not req.vip and req.paid and req.ready and not req.hold)\n",
        encoding="utf-8",
    )
    (tmp_path / "test_ci.py").write_text(
        "from types import SimpleNamespace\n"
        "from portal import portal_check\n"
        "from api import api_check\n\n"
        "def test_normal_orders_pass_both():\n"
        "    ok = SimpleNamespace(ready=True, hold=False, vip=False, paid=True)\n"
        "    held = SimpleNamespace(ready=True, hold=True, vip=False, paid=True)\n"
        "    vip_ok = SimpleNamespace(ready=True, hold=False, vip=True, paid=False)\n"
        "    for o in (ok, held, vip_ok):\n"
        "        assert portal_check(o) == api_check(o)\n",
        encoding="utf-8",
    )

    # 1. Verify existing CI is 100% GREEN!
    ci_run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "test_ci.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert ci_run.returncode == 0, ci_run.stdout + ci_run.stderr

    # 2. Run RuleDrift extraction + detection
    frags = []
    for fname in ("portal.py", "api.py"):
        src = (tmp_path / fname).read_bytes()
        frags.extend(extract("python", fname, parse("python", src), src))
    findings = detect(frags, 2)
    assert len(findings) == 1
    assert findings[0].rule == "RD002"

    # 3. Synthesize executable pytest witness test!
    wt = synthesize_witness_test(findings[0])
    assert wt is not None
    assert wt.diff_formula == "hold && ready && vip"
    assert wt.payload["hold"] is True
    assert wt.payload["ready"] is True
    assert wt.payload["vip"] is True

    test_file = tmp_path / wt.filename
    test_file.write_text(wt.source_code, encoding="utf-8")

    # 4. EXECUTE the synthesized test live -> MUST FAIL with AssertionError, proving Green CI lied!
    witness_run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", wt.filename],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert witness_run.returncode == 1, f"Expected synthesized witness test to FAIL!\n{witness_run.stdout}"
    assert "RuleDrift" in witness_run.stdout


def test_synthesized_javascript_witness_test_parses_cleanly():
    portal_js = b"export const portal = o => o.paid && o.amount > 0;\n"
    batch_js = b"export const batch = b => b.paid && b.amount >= 1;\n"
    frags = []
    for name, src in (("portal.js", portal_js), ("batch.js", batch_js)):
        frags.extend(extract("javascript", name, parse("javascript", src), src))
    findings = detect(frags, 2)
    assert len(findings) == 1

    wt = synthesize_witness_test(findings[0])
    assert wt is not None
    assert wt.filename.endswith(".test.mjs")
    assert wt.payload == {"amount": 0.5, "paid": True}
    assert 'import test from "node:test";' in wt.source_code
    assert not parse("javascript", wt.source_code.encode("utf-8")).root_node.has_error
