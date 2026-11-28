from pathlib import Path

from ruledrift import detect, pipeline
from ruledrift.config import Config

PATCH_B = Path(__file__).parent.parent / "examples" / "patch_b"


def test_detect_receives_the_configured_minimum_of_terms(monkeypatch):
    received = []
    monkeypatch.setattr(detect, "detect", lambda fragments, min_terms, **_: received.append(min_terms) or [])
    pipeline.run(PATCH_B, Config(min_terms=3))
    assert received == [3]
