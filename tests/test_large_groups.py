import time

from ruledrift import config, pipeline


def test_hundreds_of_similar_rules_stay_fast_and_form_one_finding(tmp_path):
    rules = "".join(f"def f{i}(o):\n    return o.paid and not o.hold and o.z > {i}\n\n\n" for i in range(200))
    (tmp_path / "a.py").write_text(rules, encoding="utf-8")

    started = time.perf_counter()
    findings = pipeline.run(tmp_path, config.Config()).findings

    assert time.perf_counter() - started < 10
    assert [(f.rule, len(f.locations)) for f in findings] == [("RD002", 200)]
    text = " ".join(findings[0].difference)
    assert all(f"z > {i} (a.py:{4 * i + 2})" in text for i in range(200))
    assert len(findings[0].difference) < 1000
