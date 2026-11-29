"""Integration & Quine-McCluskey tests verified against Dev B's exact Python adapter tuples."""

from ruledrift.detect import detect
from ruledrift.model import Fragment, Location
from ruledrift.normalize import normalize
from ruledrift.prover import semantic_compare


def _frag(file: str, line: int, symbol: str, tree: tuple) -> Fragment:
    return Fragment(
        language="python",
        loc=Location(file, line, line),
        span=(line * 10, line * 10 + 30),
        symbol=symbol,
        form="accept",
        tree=tree,
        bindings=(("$0", "o"),),
        text="",
    )


def test_dev_b_exact_registration_tuples_case6_duplicate_and_drift():
    # Exact tuple shape emitted by Dev B's `adapters/python.py` on examples/registration/registration.py!
    reg_tree = (
        "and",
        (
            "and",
            ("attr", "$0", "email_verified"),
            ("compare", ("attr", "$0", "age"), ">=", ("literal", "integer", "18")),
        ),
        ("compare", ("attr", "$0", "status"), "==", ("literal", "string", "pending")),
    )
    findings = detect([
        _frag("registration.py", 5, "register_web", reg_tree),
        _frag("registration.py", 9, "register_mobile", reg_tree),
    ])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"
    assert findings[0].risk == "MEDIUM"
    assert findings[0].edits_required == 2

    # Drifted mobile copy: `age >= 21` instead of `age >= 18`!
    reg_drifted = (
        "and",
        (
            "and",
            ("attr", "$0", "email_verified"),
            ("compare", ("attr", "$0", "age"), ">=", ("literal", "integer", "21")),
        ),
        ("compare", ("attr", "$0", "status"), "==", ("literal", "string", "pending")),
    )
    drift = detect([
        _frag("registration.py", 5, "register_web", reg_tree),
        _frag("registration.py", 9, "register_mobile", reg_drifted),
    ])
    assert len(drift) == 1
    assert drift[0].rule == "RD002"
    assert drift[0].risk == "LOW"  # another age limit: reported, not blocking
    assert drift[0].difference[0] == (
        "comparison differs: age >= 18 (registration.py:5) vs age >= 21 (registration.py:9)"
    )
    assert "age = 18" in drift[0].difference[1]


def test_dev_b_chained_comparison_and_global_call_names_preserved():
    # Python chained `0 < o.amount < 100` emitted by Dev B as 5-element infix compare!
    chained = (
        "and",
        ("attr", "$0", "paid"),
        ("compare", ("literal", "integer", "0"), "<", ("attr", "$0", "amount"), "<", ("literal", "integer", "100")),
    )
    flat = (
        "and",
        ("attr", "$0", "paid"),
        ("compare", ("attr", "$0", "amount"), ">", ("literal", "integer", "0")),
        ("compare", ("attr", "$0", "amount"), "<", ("literal", "integer", "100")),
    )
    assert normalize(_frag("a.py", 1, "a", chained)) == normalize(_frag("b.py", 1, "b", flat))

    # Dev B call + keyword + global ("name", "can_dispatch") must NOT be alpha-renamed!
    call_a = ("and", "$0", ("call", ("name", "can_dispatch"), "$1", ("keyword", "minimum", "$2")))
    call_b = ("and", "$0", ("call", ("name", "other_fn"), "$1", ("keyword", "minimum", "$2")))
    assert normalize(_frag("a.py", 1, "a", call_a)) != normalize(_frag("b.py", 1, "b", call_b))

    # Dev B `is not None` as two tokens ("is", "not") + len(items) > 0 -> filtered as existence check!
    null_len = (
        "and",
        ("compare", "$0", "is", "not", ("literal", "none", "None")),
        ("compare", ("call", ("name", "len"), "$0"), ">", ("literal", "integer", "0")),
    )
    assert detect([_frag("a.py", 1, "a", null_len), _frag("b.py", 1, "b", null_len)]) == []


def test_quine_mccluskey_exact_differential_formula_on_vip_and_boundary_bugs():
    # 1. VIP hold-bypass bug: F1 XOR F2 minimizes to exact single cube `hold && ready && vip`!
    portal = (
        "and",
        ("attr", "o", "ready"),
        ("not", ("attr", "o", "hold")),
        ("or", ("attr", "o", "vip"), ("attr", "o", "paid")),
    )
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
    sem = semantic_compare(normalize(_frag("p.js", 1, "p", portal)), normalize(_frag("a.js", 1, "a", api_buggy)))
    assert sem is not None
    assert sem.diff_formula == "hold && ready && vip"

    findings = detect([_frag("p.js", 1, "p", portal), _frag("a.js", 1, "a", api_buggy)])
    assert findings[0].difference[0] == "diverges when: hold && ready && vip [a.js:1 vs p.js:1]"
    assert findings[0].difference[1].startswith("witness: ")

    # 2. Boundary drift `paid && amount > 0` vs `paid && amount >= 1` -> exact interval `paid && 0 < amount < 1`!
    c1 = ("and", ("attr", "$0", "paid"), ("compare", ("attr", "$0", "amount"), ">", ("literal", "integer", "0")))
    c2 = ("and", ("attr", "$0", "paid"), ("compare", ("attr", "$0", "amount"), ">=", ("literal", "integer", "1")))
    sem_num = semantic_compare(normalize(_frag("p.py", 1, "p", c1)), normalize(_frag("b.py", 1, "b", c2)))
    assert sem_num is not None
    assert sem_num.diff_formula == "paid && 0 < amount < 1"

    # 3. Roaming missing 'DE' -> exact condition `active && region == 'DE'`!
    r1 = ("and", ("attr", "$0", "active"), ("in", ("attr", "$0", "region"), ("lit", "SK"), ("lit", "CZ"), ("lit", "DE")))
    r2 = ("and", ("attr", "$0", "active"), ("in", ("attr", "$0", "region"), ("lit", "SK"), ("lit", "CZ")))
    sem_enum = semantic_compare(normalize(_frag("p.py", 1, "p", r1)), normalize(_frag("b.py", 1, "b", r2)))
    assert sem_enum is not None
    assert sem_enum.diff_formula == "active && region == 'DE'"


def test_dev_b_expr_container_in_membership_dogfood_regression():
    # Exact tuple Dev B's Python adapter emits for `x in ("int", "float")` vs `x in ("str", "null")`!
    num_lit = (
        "and",
        ("compare", ("call", ("name", "len"), "$0"), "==", ("literal", "integer", "3")),
        ("compare", ("expr", "node[0]"), "==", ("literal", "string", "lit")),
        ("compare", ("expr", "node[1]"), "in", ("expr", '("int", "float")')),
    )
    eq_lit = (
        "and",
        ("compare", ("call", ("name", "len"), "$0"), "==", ("literal", "integer", "3")),
        ("compare", ("expr", "node[0]"), "==", ("literal", "string", "lit")),
        ("compare", ("expr", "node[1]"), "in", ("expr", '("str", "null")')),
    )
    # Disjoint string sets MUST NOT be grouped as duplicates or drift!
    assert detect([_frag("a.py", 1, "_is_num_lit", num_lit), _frag("b.py", 1, "_is_eq_lit", eq_lit)]) == []

    # Real Python `active and region in ("SK", "CZ", "DE")` parsed by Dev B's adapter!
    roam_full = (
        "and",
        ("attr", "$0", "active"),
        ("compare", ("attr", "$0", "region"), "in", ("expr", '("SK", "CZ", "DE")')),
    )
    roam_miss = (
        "and",
        ("attr", "$0", "active"),
        ("compare", ("attr", "$0", "region"), "in", ("expr", '["SK", "CZ"]')),
    )
    drift = detect([_frag("web.py", 1, "web", roam_full), _frag("batch.py", 1, "batch", roam_miss)])
    assert len(drift) == 1
    assert drift[0].rule == "RD002"
    assert drift[0].difference[0] == "diverges when: active && region == 'DE' [batch.py:1 vs web.py:1]"
    assert drift[0].difference[1].startswith("witness: ")


def test_dev_b_predicate_in_and_not_in_lowering():
    # Exact tuple shape emitted by PR #13 `adapters/python.py` for `in` and `not in`!
    accept_in = (
        "and",
        ("attr", "$0", "active"),
        ("predicate", "in", ("attr", "$0", "region"), ("expr", '("SK", "CZ", "DE")')),
    )
    reject_not_in = (
        "or",
        ("not", ("attr", "$0", "active")),
        ("predicate", "not in", ("attr", "$0", "region"), ("expr", '("SK", "CZ", "DE")')),
    )
    f_accept = _frag("portal.py", 1, "portal", accept_in)
    f_reject = Fragment(
        language="python",
        loc=Location("api.py", 1, 4),
        span=(10, 40),
        symbol="api",
        form="reject",
        tree=reject_not_in,
        bindings=(("$0", "req"),),
        text="",
    )
    assert normalize(f_accept) == normalize(f_reject)
    findings = detect([f_accept, f_reject])
    assert len(findings) == 1
    assert findings[0].rule == "RD001"
