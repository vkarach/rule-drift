"""Tests for the Exact Bit-Vector Truth-Table & Theory-Cell Semantic Prover."""

from ruledrift.detect import detect
from ruledrift.model import Fragment, Location
from ruledrift.normalize import normalize
from ruledrift.prover import semantic_compare, semantic_fingerprint


def _frag(file: str, line: int, symbol: str, tree: tuple, *, form: str = "accept") -> Fragment:
    return Fragment(
        language="javascript",
        loc=Location(file, line, line),
        span=(line * 10, line * 10 + 30),
        symbol=symbol,
        form=form,  # type: ignore[arg-type]
        tree=tree,
        bindings=(("$0", "o"),),
        text="",
    )


def test_prover_matches_nested_if_elif_else_resolution_rewrite():
    # Portal: o.ready && !o.hold && (o.vip || o.paid)
    portal = (
        "and",
        ("attr", "o", "ready"),
        ("not", ("attr", "o", "hold")),
        ("or", ("attr", "o", "vip"), ("attr", "o", "paid")),
    )
    # API (rewritten as mutually exclusive branches with `!req.vip` in else-branch!):
    # (req.vip && req.ready && !req.hold) || (!req.vip && req.paid && req.ready && !req.hold)
    api = (
        "or",
        ("and", ("attr", "req", "vip"), ("attr", "req", "ready"), ("not", ("attr", "req", "hold"))),
        (
            "and",
            ("not", ("attr", "req", "vip")),
            ("attr", "req", "paid"),
            ("attr", "req", "ready"),
            ("not", ("attr", "req", "hold")),
        ),
    )
    # Batch (nested ternary): job.ready ? (job.hold ? false : (job.vip ? true : job.paid)) : false
    batch = (
        "ite",
        ("attr", "job", "ready"),
        (
            "ite",
            ("attr", "job", "hold"),
            False,
            ("ite", ("attr", "job", "vip"), True, ("attr", "job", "paid")),
        ),
        False,
    )

    f_portal = _frag("portal.js", 3, "portal", portal)
    f_api = _frag("api.js", 8, "api", api)
    f_batch = _frag("batch.js", 12, "batch", batch)

    fp1 = semantic_fingerprint(normalize(f_portal))
    fp2 = semantic_fingerprint(normalize(f_api))
    fp3 = semantic_fingerprint(normalize(f_batch))
    assert fp1 is not None and fp2 is not None and fp3 is not None
    assert fp1.key() == fp2.key() == fp3.key()

    findings = detect([f_portal, f_api, f_batch])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"
    assert findings[0].risk == "MEDIUM"
    assert findings[0].edits_required == 3


def test_prover_collapses_redundant_numeric_interval_split():
    # Portal: o.paid && o.amount > 0 && o.amount < 100
    portal = (
        "and",
        ("attr", "o", "paid"),
        ("cmp", ">", ("attr", "o", "amount"), 0),
        ("cmp", "<", ("attr", "o", "amount"), 100),
    )
    # Batch (AI split the interval at 50!):
    # (job.paid && job.amount > 0 && job.amount <= 50) || (job.paid && job.amount > 50 && job.amount < 100)
    batch = (
        "or",
        (
            "and",
            ("attr", "job", "paid"),
            ("cmp", ">", ("attr", "job", "amount"), 0),
            ("cmp", "<=", ("attr", "job", "amount"), 50),
        ),
        (
            "and",
            ("attr", "job", "paid"),
            ("cmp", ">", ("attr", "job", "amount"), 50),
            ("cmp", "<", ("attr", "job", "amount"), 100),
        ),
    )

    findings = detect([_frag("portal.js", 2, "portal", portal), _frag("batch.js", 9, "batch", batch)])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"
    assert findings[0].edits_required == 2


def test_prover_handles_mutually_exclusive_enum_branches():
    # Portal: role == 'admin' || (role == 'editor' && active)
    portal = (
        "or",
        ("cmp", "==", ("attr", "u", "role"), ("lit", "admin")),
        ("and", ("cmp", "==", ("attr", "u", "role"), ("lit", "editor")), ("attr", "u", "active")),
    )
    # API: role == 'admin' || (role != 'admin' && role == 'editor' && active)
    api = (
        "or",
        ("cmp", "==", ("attr", "req", "role"), ("lit", "admin")),
        (
            "and",
            ("cmp", "!=", ("attr", "req", "role"), ("lit", "admin")),
            ("cmp", "==", ("attr", "req", "role"), ("lit", "editor")),
            ("attr", "req", "active"),
        ),
    )
    findings = detect([_frag("portal.py", 1, "portal", portal), _frag("api.py", 1, "api", api)])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"


def test_prover_catches_subtle_vip_hold_bypass_bug_with_exact_counterexample():
    # Portal: o.ready && !o.hold && (o.vip || o.paid)
    portal = (
        "and",
        ("attr", "o", "ready"),
        ("not", ("attr", "o", "hold")),
        ("or", ("attr", "o", "vip"), ("attr", "o", "paid")),
    )
    # API (AI bug: forgot `!req.hold` ONLY on the VIP branch! Passes normal tests!)
    # (req.vip && req.ready) || (!req.vip && req.paid && req.ready && !req.hold)
    api_buggy = (
        "or",
        ("and", ("attr", "req", "vip"), ("attr", "req", "ready")),
        (
            "and",
            ("not", ("attr", "req", "vip")),
            ("attr", "req", "paid"),
            ("attr", "req", "ready"),
            ("not", ("attr", "req", "hold")),
        ),
    )

    findings = detect([
        _frag("portal.js", 3, "portal", portal),
        _frag("api.js", 10, "api", api_buggy),
    ])
    assert len(findings) == 1
    f = findings[0]
    assert f.rule == "RD002"
    assert f.risk == "HIGH"
    assert f.difference[0] == "diverges when: hold && ready && vip [api.js:10 vs portal.js:3]"
    assert "hold=true" in f.difference[1]
    assert "ready=true" in f.difference[1]
    assert "vip=true" in f.difference[1]
    assert len(f.hint) < 100


def test_case3_missing_term_now_includes_concrete_boolean_witness():
    with_label = (
        "and",
        ("attr", "$0", "ready"),
        ("not", ("attr", "$0", "hold")),
        ("attr", "$0", "label"),
    )
    without_label = ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))
    findings = detect([
        _frag("portal.js", 2, "portal", with_label),
        _frag("batch.js", 2, "batch", without_label),
    ])
    assert len(findings) == 1
    assert findings[0].rule == "RD002"
    assert findings[0].difference[0] == "missing term: label (absent in batch.js:2; present in 1 of 2 copies)"
    witness = findings[0].difference[1]
    assert witness.startswith("witness: ")
    assert "hold=false" in witness
    assert "label=false" in witness
    assert "ready=true" in witness


def test_prover_rejects_disjoint_opposite_rules_and_tautologies():
    # Case 5: ready && !hold vs ready && hold -> Jaccard 0.0 -> NOT grouped
    t1 = normalize(_frag("a.js", 1, "a", ("and", ("attr", "$0", "ready"), ("not", ("attr", "$0", "hold")))))
    t2 = normalize(_frag("b.js", 1, "b", ("and", ("attr", "$0", "ready"), ("attr", "$0", "hold"))))
    diff = semantic_compare(t1, t2)
    assert diff is not None
    assert not diff.equivalent
    assert diff.jaccard == 0.0
    assert detect([_frag("a.js", 1, "a", t1), _frag("b.js", 1, "b", t2)]) == []

    # Tautology (a || !a) has 0 essential atoms -> never flagged as a business rule
    taut = ("or", ("attr", "$0", "ready"), ("not", ("attr", "$0", "ready")))
    assert detect([_frag("a.js", 1, "a", taut), _frag("b.js", 1, "b", taut)]) == []


def test_linear_arithmetic_equivalence_and_drift_witness():
    # amount - 10 >= 0  ===  amount + 5 >= 15  ===  amount >= 10
    p1 = ("and", ("attr", "o", "paid"), ("cmp", ">=", ("-", ("attr", "o", "amount"), 10), 0))
    p2 = ("and", ("attr", "req", "paid"), ("cmp", ">=", ("+", ("attr", "req", "amount"), 5), 15))
    p3 = ("and", ("attr", "job", "paid"), ("cmp", ">=", ("attr", "job", "amount"), 10))

    findings = detect([
        _frag("portal.py", 1, "portal", p1),
        _frag("api.py", 1, "api", p2),
        _frag("batch.py", 1, "batch", p3),
    ])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"
    assert findings[0].edits_required == 3

    # Subtle linear drift: amount - 10 > 0  vs  amount >= 10  -> witness: amount = 10!
    drifted = ("and", ("attr", "x", "paid"), ("cmp", ">", ("-", ("attr", "x", "amount"), 10), 0))
    drift_findings = detect([
        _frag("portal.py", 1, "portal", p3),
        _frag("batch.py", 1, "batch", drifted),
    ])
    assert len(drift_findings) == 1
    assert drift_findings[0].rule == "RD002"
    assert any("amount = 10" in d for d in drift_findings[0].difference)


def test_relational_trichotomy_equivalence_and_boundary_drift():
    # paid && (balance > total || balance == total)  ===  paid && balance - total >= 0
    split_rel = (
        "and",
        ("attr", "o", "paid"),
        ("or", ("cmp", ">", ("attr", "o", "balance"), ("attr", "o", "total")), ("cmp", "==", ("attr", "o", "balance"), ("attr", "o", "total"))),
    )
    diff_rel = (
        "and",
        ("attr", "req", "paid"),
        ("cmp", ">=", ("-", ("attr", "req", "balance"), ("attr", "req", "total")), 0),
    )
    eq_findings = detect([
        _frag("portal.py", 1, "portal", split_rel),
        _frag("api.py", 1, "api", diff_rel),
    ])
    assert len(eq_findings) == 1
    assert eq_findings[0].rule == "RD001"

    # Subtle 2-field boundary drift: paid && balance >= total  vs  paid && balance > total
    strict_rel = (
        "and",
        ("attr", "job", "paid"),
        ("cmp", ">", ("attr", "job", "balance"), ("attr", "job", "total")),
    )
    drift = detect([
        _frag("portal.py", 1, "portal", diff_rel),
        _frag("batch.py", 1, "batch", strict_rel),
    ])
    assert len(drift) == 1
    assert drift[0].rule == "RD002"
    assert any("balance == total" in d for d in drift[0].difference)


def test_telecom_roaming_membership_equivalence_and_missing_country_witness():
    # Portal: active && region in ["SK", "CZ", "DE"]
    in_set = (
        "and",
        ("attr", "a", "active"),
        ("in", ("attr", "a", "region"), ("lit", "SK"), ("lit", "CZ"), ("lit", "DE")),
    )
    # API: active && (region == "SK" || region == "CZ" || region == "DE")
    or_eq = (
        "and",
        ("attr", "b", "active"),
        (
            "or",
            ("cmp", "==", ("attr", "b", "region"), ("lit", "SK")),
            ("cmp", "==", ("attr", "b", "region"), ("lit", "CZ")),
            ("cmp", "==", ("attr", "b", "region"), ("lit", "DE")),
        ),
    )
    eq = detect([_frag("portal.py", 1, "portal", in_set), _frag("api.py", 1, "api", or_eq)])
    assert len(eq) == 1
    assert eq[0].rule == "RD001"

    # Batch forgot "DE" in roaming list!
    missing_de = (
        "and",
        ("attr", "c", "active"),
        ("in", ("attr", "c", "region"), ("lit", "SK"), ("lit", "CZ")),
    )
    drift = detect([_frag("portal.py", 1, "portal", in_set), _frag("batch.py", 1, "batch", missing_de)])
    assert len(drift) == 1
    assert drift[0].rule == "RD002"
    assert drift[0].difference[0] == "diverges when: active && region == 'DE' [batch.py:1 vs portal.py:1]"
    assert "active=true" in drift[0].difference[1]
    assert "region='DE'" in drift[0].difference[1]
