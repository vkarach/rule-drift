"""Detection cost must not grow with work whose answer is already known."""
from ruledrift import config, detect, pipeline, prover


def _spy(monkeypatch, name):
    calls = []
    real = getattr(detect, name)

    def wrapper(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(detect, name, wrapper)
    return calls


def _run(tmp_path, code):
    (tmp_path / "m.py").write_text(code, encoding="utf-8")
    return pipeline.run(tmp_path, config.load(tmp_path))


def test_rules_without_a_common_name_are_not_aligned(tmp_path, monkeypatch):
    aligned = _spy(monkeypatch, "_iter_var_alignments")
    _run(tmp_path, "def a(o):\n    return o.ready and o.paid\n\n\ndef b(o):\n    return o.left and o.right\n")
    assert not aligned


def test_rules_sharing_a_name_are_still_compared(tmp_path):
    report = _run(tmp_path, "def a(o):\n    return o.ready and o.paid and o.label\n\n\n"
                            "def b(x):\n    return x.ready and x.paid\n")
    assert [f.rule for f in report.findings] == ["RD002"]


def test_a_fingerprint_is_computed_once_per_condition(tmp_path):
    prover.semantic_fingerprint.cache_clear()
    code = "".join(f"def f{i}(o):\n    return o.ready or o.age > {i} or o.flag{i}\n\n\n" for i in range(12))
    _run(tmp_path, code)
    info = prover.semantic_fingerprint.cache_info()
    assert info.hits > info.misses
