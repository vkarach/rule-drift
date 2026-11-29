"""The generated corpus: correct projects pass, every copy and drift is found (tools/corpus.py)."""
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


def load_corpus():
    path = Path(__file__).resolve().parents[1] / "tools" / "corpus.py"
    spec = spec_from_file_location("corpus", path)
    module = module_from_spec(spec)
    sys.modules["corpus"] = module  # dataclasses look the module up while the class is built
    spec.loader.exec_module(module)
    return module


def test_every_generated_project_gets_its_verdict(tmp_path):
    corpus = load_corpus()
    cases = corpus.build()
    score, failures = corpus.evaluate(tmp_path, cases)
    assert failures == []
    assert score["clean"]["ok"] >= 250 and score["copy"]["ok"] >= 100
    assert {kind for kind in score if kind.startswith("drift:")} == {
        "drift:missing", "drift:negated", "drift:threshold", "drift:typo",
    }


def test_the_corpus_is_reproducible():
    corpus = load_corpus()
    assert corpus.build(5) == corpus.build(5)
    assert corpus.build(5) != corpus.build(6)
