"""Tests for Zero-Config Behavioral Coupling Prover (Patch A 100% vs Patch B 33%)."""

from pathlib import Path

from ruledrift.adapters import extract
from ruledrift.experiment.coupling import measure_coupling
from ruledrift.parsing import parse


def _write_dispatch_project(root: Path, *, shared: bool) -> None:
    if shared:
        (root / "dispatch.py").write_text(
            "def can_dispatch(o):\n"
            "    return o.ready and not o.hold\n\n"
            "def portal(o):\n"
            "    return can_dispatch(o)\n\n"
            "def api(o):\n"
            "    return can_dispatch(o)\n\n"
            "def batch(o):\n"
            "    return can_dispatch(o)\n",
            encoding="utf-8",
        )
    else:
        (root / "dispatch.py").write_text(
            "def portal(o):\n"
            "    return o.ready and not o.hold\n\n"
            "def api(o):\n"
            "    return o.ready and not o.hold\n\n"
            "def batch(o):\n"
            "    return o.ready and not o.hold\n",
            encoding="utf-8",
        )

    (root / "test_dispatch.py").write_text(
        "from types import SimpleNamespace\n"
        "from dispatch import portal, api, batch\n\n"
        "OK = SimpleNamespace(ready=True, hold=False)\n"
        "HELD = SimpleNamespace(ready=True, hold=True)\n\n"
        "def test_portal_ok(): assert portal(OK) is True\n"
        "def test_portal_held(): assert portal(HELD) is False\n"
        "def test_api_ok(): assert api(OK) is True\n"
        "def test_api_held(): assert api(HELD) is False\n"
        "def test_batch_ok(): assert batch(OK) is True\n"
        "def test_batch_held(): assert batch(HELD) is False\n",
        encoding="utf-8",
    )


def test_zero_config_coupling_separates_patch_a_100pct_from_patch_b_33pct(tmp_path: Path):
    dir_a = tmp_path / "patch_a"
    dir_b = tmp_path / "patch_b"
    dir_a.mkdir()
    dir_b.mkdir()
    _write_dispatch_project(dir_a, shared=True)
    _write_dispatch_project(dir_b, shared=False)

    orig_a = (dir_a / "dispatch.py").read_bytes()
    orig_b = (dir_b / "dispatch.py").read_bytes()

    # Extract target fragments with Dev B's real Python adapter (raw bytes, matching pipeline.py)
    frags_a = extract("python", "dispatch.py", parse("python", orig_a), orig_a)
    frags_b = extract("python", "dispatch.py", parse("python", orig_b), orig_b)

    target_a = next(f for f in frags_a if f.symbol == "can_dispatch")
    target_b = next(f for f in frags_b if f.symbol == "portal")

    res_a = measure_coupling(dir_a, target_a, test_args=("test_dispatch.py",))
    res_b = measure_coupling(dir_b, target_b, test_args=("test_dispatch.py",))

    # Original files must NEVER be modified!
    assert (dir_a / "dispatch.py").read_bytes() == orig_a
    assert (dir_b / "dispatch.py").read_bytes() == orig_b

    # Patch A: mutating the 1 shared rule makes ALL 6/6 tests react -> 100% coupling!
    assert res_a.status == "ok"
    assert len(res_a.baseline_passed) == 6
    assert len(res_a.tests_reacted) == 6
    assert len(res_a.tests_silent) == 0
    assert res_a.coupling_ratio == 1.0
    assert res_a.silent_ratio == 0.0
    assert "not (o.ready and not o.hold)" in res_a.unified_diff

    # Patch B: mutating `portal` makes only 2/6 tests react; 4/6 (api + batch) stay SILENTLY GREEN!
    assert res_b.status == "ok"
    assert len(res_b.baseline_passed) == 6
    assert len(res_b.tests_reacted) == 2
    assert len(res_b.tests_silent) == 4
    assert res_b.coupling_ratio == round(2 / 6, 4)
    assert res_b.silent_ratio == round(4 / 6, 4)
    assert all("api" in t or "batch" in t for t in res_b.tests_silent)
    assert all("portal" in t for t in res_b.tests_reacted)
